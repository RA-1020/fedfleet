"""Cost per training round, for the provider and for the customer.

Clouds bill by the hour and by the gigabyte, not by the round, so a cost per round is an
attribution. This module turns one row of rounds.jsonl into money with a rate card
(deploy/rates.toml) and these rules:

  Provider (runs the aggregator):
    aggregator   = round wall time x the aggregator VM's hourly rate
    egress down  = bytes sent to the sites x the aggregator's egress rate
    storage      = the off-site backup of the round (task 10.6): the bytes the round adds to
                   Blob storage (its checkpoint, about the size of one exchanged update, plus
                   its log line) x the storage price x the months they are kept, plus the
                   write operations the backup makes for the round
  Customer (owns the sites):
    site compute = round wall time x each asked site's hourly rate (a VM is billed while it
                   waits, so occupancy, not busy time, is what the bill sees)
    egress up    = bytes each site sent back x that site's egress rate

The round wall time is the time from the previous row to this one (training, aggregation,
global evaluation and checkpoint), so the rounds of a run add up to the run. Busy time
(setup + training) is reported beside it, as the share a perfectly elastic site would pay.

Network by tier (network_by_tier): free allowances are monthly, so they cannot be applied to
one round. network_by_tier() adds up each payer's outbound bytes per calendar month (UTC) and
splits them into the free tier and the billed tier, with egress_free_gb_per_month from the
rate card. This is the only place free tiers are applied; every other figure is a list price.

Not per round, so kept apart: the report function's cost per call (report_cost), and the
fixed monthly costs (disks, addresses, the state backups every 5 minutes), which D2 reports
as fixed costs.

Prices are list prices, before free tiers and credits: the Oracle aggregator is an Always
Free shape and the first 100 GB of Azure egress each month is free, so the bill can be
lower than the list-price figure. Every rate comes from the rate card, with its source.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

GB = 1e9  # cloud price lists bill decimal gigabytes


def load_rates(path: str | Path) -> dict:
    with open(Path(path).expanduser(), "rb") as f:
        rates = tomllib.load(f)
    agg = rates.get("aggregator", {})
    if "usd_per_hour" not in agg:
        agg["usd_per_hour"] = (agg.get("ocpus", 0) * agg.get("usd_per_ocpu_hour", 0)
                               + agg.get("memory_gb", 0) * agg.get("usd_per_gb_hour", 0))
    rates["aggregator"] = agg
    return rates


def storage_cost(row: dict, rates: dict) -> float:
    """Backup storage attributed to one round; 0 without a [storage] section in the rate card."""
    st = rates.get("storage")
    if not st:
        return 0.0
    stored = (row.get("checkpoint_bytes") or row.get("bytes_per_update") or 0) + st.get("row_bytes", 0)
    data = stored / GB * st.get("usd_per_gb_month", 0.0) * st.get("retention_months", 1.0)
    writes = st.get("writes_per_round", 0) * st.get("usd_per_10k_writes", 0.0) / 10_000
    return data + writes


def report_cost(rates: dict, seconds: float | None = None) -> float:
    """List price of one call to the report function (memory x run time + the call itself)."""
    rp = rates.get("report")
    if not rp:
        return 0.0
    secs = rp.get("seconds_per_report", 0.0) if seconds is None else seconds
    return rp.get("memory_gb", 0.0) * secs * rp.get("usd_per_gb_second", 0.0) + rp.get("usd_per_execution", 0.0)


def _site_rate(rates: dict, site) -> dict:
    sites = rates.get("sites", {})
    if site is not None and str(site) in sites:
        return sites[str(site)]
    return rates.get("default_site", {"name": "unknown", "usd_per_hour": 0.0})


def round_cost(row: dict, rates: dict, wall_seconds: float | None = None,
               asked_sites: list | None = None) -> dict:
    """Cost of one metrics row. wall_seconds defaults to the row's train_round_seconds.

    asked_sites: site ids that were asked this round. Sites that replied are known from
    the row; a site that was asked but never replied still occupied its machine, but the
    row only has its node id, so it is charged at the default_site rate and counted.
    """
    wall = float(wall_seconds if wall_seconds is not None else row.get("train_round_seconds") or 0.0)
    agg = rates["aggregator"]
    sites_out = []
    customer_compute = customer_egress = busy_total = 0.0
    replied = row.get("sites") or []
    for s in replied:
        r = _site_rate(rates, s.get("site"))
        compute = wall * r.get("usd_per_hour", 0.0) / 3600
        busy_s = (s.get("setup_seconds") or 0.0) + (s.get("train_seconds") or 0.0)
        busy = busy_s * r.get("usd_per_hour", 0.0) / 3600
        # The site's own upload size (smaller with compression); older rows only have the
        # update size, which equals the upload when nothing is compressed.
        sent = _site_sent(row, s)
        up = sent * r.get("egress_usd_per_gb", 0.0) / GB
        customer_compute += compute
        customer_egress += up
        busy_total += busy
        sites_out.append({"site": s.get("site"), "name": r.get("name"),
                          "compute_usd": compute, "busy_usd": busy, "egress_usd": up})
    missing = row.get("nodes_missing") or []
    if missing:
        r = rates.get("default_site", {"name": "unknown", "usd_per_hour": 0.0})
        for node in missing:
            compute = wall * r.get("usd_per_hour", 0.0) / 3600
            customer_compute += compute
            sites_out.append({"node": node, "name": r.get("name"), "missing": True,
                              "compute_usd": compute, "busy_usd": 0.0, "egress_usd": 0.0})
    provider_compute = wall * agg["usd_per_hour"] / 3600
    provider_egress = row.get("bytes_down", 0) * agg.get("egress_usd_per_gb", 0.0) / GB
    provider_storage = storage_cost(row, rates)
    provider = provider_compute + provider_egress + provider_storage
    customer = customer_compute + customer_egress
    return {
        "wall_seconds": round(wall, 3),
        "provider_usd": provider,
        "provider_compute_usd": provider_compute,
        "provider_egress_usd": provider_egress,
        "provider_storage_usd": provider_storage,
        "customer_usd": customer,
        "customer_compute_usd": customer_compute,
        "customer_busy_usd": busy_total,
        "customer_egress_usd": customer_egress,
        "total_usd": provider + customer,
        "sites": sites_out,
        "basis": "list prices before free tiers and credits",
    }


def _site_sent(row: dict, s: dict) -> int:
    return s.get("bytes_up") if s.get("bytes_up") is not None else row.get("bytes_per_update", 0) or 0


def network_by_tier(rows: list[dict], rates: dict) -> list[dict]:
    """Outbound bytes per payer and UTC month, split into the free and the billed tier.

    Payers: the aggregator (bytes sent down to the sites) and each site (bytes sent up).
    A month's first egress_free_gb_per_month GB are free; the rest is billed at the payer's
    egress_usd_per_gb. Rows of several runs can be passed together, since allowances are
    shared within a month. Rows without a timestamp go to month "unknown".
    """
    import time

    totals: dict[tuple[str, str], int] = {}
    for row in rows:
        if "round" not in row or row["round"] == 0 or "train_round_seconds" not in row:
            continue
        ts = row.get("timestamp")
        month = time.strftime("%Y-%m", time.gmtime(ts)) if ts is not None else "unknown"
        key = (month, "aggregator")
        totals[key] = totals.get(key, 0) + (row.get("bytes_down", 0) or 0)
        for s in row.get("sites") or []:
            key = (month, f"site {s.get('site')}")
            totals[key] = totals.get(key, 0) + _site_sent(row, s)
    out = []
    for (month, payer), sent in sorted(totals.items()):
        r = rates["aggregator"] if payer == "aggregator" else _site_rate(rates, payer.split(" ", 1)[1])
        gb = sent / GB
        free_gb = min(gb, r.get("egress_free_gb_per_month", 0.0))
        billed_gb = gb - free_gb
        price = r.get("egress_usd_per_gb", 0.0)
        out.append({"month": month, "payer": payer, "name": r.get("name"), "bytes": sent,
                    "free_gb": free_gb, "billed_gb": billed_gb,
                    "list_usd": gb * price, "billed_usd": billed_gb * price})
    return out


def run_costs(rows: list[dict], rates: dict) -> list[tuple[dict, dict]]:
    """Cost every training round of a run; wall time = gap to the previous row."""
    out, prev_ts = [], None
    for row in rows:
        ts = row.get("timestamp")
        if "round" in row and row["round"] != 0 and "train_round_seconds" in row:
            wall = ts - prev_ts if (ts is not None and prev_ts is not None) else None
            out.append((row, round_cost(row, rates, wall)))
        prev_ts = ts
    return out
