"""CommsFedAvg: FedAvg plus the measurements FedFleet is about.

For every round it records bytes sent to nodes, bytes received back, how many nodes
were asked and how many answered (dropouts), round duration and accuracy, writes one
JSON line per round, and saves a checkpoint so a restarted aggregator can resume.

Each round also lists every site that replied ("sites"): its sample count, its own
measured setup and training time (site clock only, so exact), and its turnaround: the
time from the aggregator creating the instruction to the site creating its reply. The
turnaround compares two machines' clocks, so it is only as exact as their clock sync.
Nodes that were asked but sent no valid reply are listed in "nodes_missing".
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Iterable
from pathlib import Path

import torch
from flwr.app import ArrayRecord, ConfigRecord, Message, MetricRecord
from flwr.serverapp import Grid
from flwr.serverapp.strategy import DifferentialPrivacyClientSideFixedClipping, FedAvg, Strategy
from flwr.serverapp.strategy.strategy_utils import aggregate_metricrecords

from fedfleet.compress import decode_content
from fedfleet.cost import round_cost

# Metrics that describe one site and mean nothing when averaged across sites.
PER_SITE_ONLY = ("site",)


def aggregate_train_metrics(records, weighting_key: str) -> MetricRecord:
    """Flower's weighted average of the sites' metrics, minus the per-site-only keys."""
    metrics = aggregate_metricrecords(records, weighting_key)
    for key in PER_SITE_ONLY:
        if key in metrics:
            del metrics[key]
    return metrics


def _seconds(value) -> float | None:
    return None if value is None else round(float(value), 3)


# Weight key sent by every site. With differential privacy on, FedAvg averages by this
# key (always 1), because Flower's privacy accountant requires equal site weights.
DP_WEIGHT_KEY = "dp-weight"
# fraction_train for DP runs: int(online * DP_FRACTION) is 0, so FedAvg asks min_train_nodes.
DP_FRACTION = 1e-6


def accounting_params(dp: dict) -> tuple[float, int]:
    """(noise multiplier, population) of the Gaussian event one DP round composes.

    central: the aggregator adds noise of std z * C / n to the mean of n clipped updates; one
    site joining or leaving changes the sum by at most C, so the event is (z, n sites).
    local: each site adds noise of std z * C to its own clipped update and the aggregator adds
    none. Local DP protects a site against the aggregator itself, so the neighbouring inputs
    are any two datasets of that one site: two clipped updates can be 2C apart. A Gaussian of
    std z * C with sensitivity 2C is the unit-sensitivity Gaussian with multiplier z / 2, and
    nothing is sampled, so the event is (z / 2, population 1), composed once per round in
    which the site sends. The epsilon is per site, not for the federation.
    """
    if str(dp.get("mode", "central")) == "local":
        return float(dp["noise_multiplier"]) / 2.0, 1
    return float(dp["noise_multiplier"]), int(dp["sites"])


def new_accountant(dp: dict):
    """Flower's RDP accountant for this run's DP settings (see accounting_params)."""
    from flwr.serverapp import NeighboringRelation, PrivacyConfig, RdpAccountant, SamplingMethod
    _, population = accounting_params(dp)
    return RdpAccountant(PrivacyConfig(
        target_delta=float(dp["delta"]), population_size=population,
        neighboring_relation=NeighboringRelation.ADD_OR_REMOVE_ONE,
        sampling_method=SamplingMethod.NO_AMPLIFICATION,
        max_epsilon=dp.get("max_epsilon")))


def round_event(dp: dict):
    """The Gaussian event of one DP round (see accounting_params)."""
    from flwr.supercore.privacy_accounting import GaussianPrivacyEvent
    z, population = accounting_params(dp)
    return GaussianPrivacyEvent(noise_multiplier=z, sample_size=population, population_size=population)


def affordable_releases(dp: dict, dp_state: dict | None, budget: float, wanted: int) -> tuple[int, float, float]:
    """How many more DP releases fit under max_epsilon (Flower's budget), given the ledger so far.

    Flower's DP wrapper enforces the same limit by raising PrivacyBudgetExhausted at the start
    of the round that would pass it, which ends the run with an error. FedFleet asks this
    function first and runs only the rounds that fit, so the run ends cleanly at the last one;
    Flower's check stays armed behind it. Same accountant, same event, same "> limit" test.

    Every round composes at most one identical Gaussian event (round_event: the aggregator's
    release under central DP, each site's own release under local DP), so the epsilon after
    k more rounds is known before the run starts. A round that releases nothing spends
    nothing, so the real epsilon can only be lower.
    Returns (k, epsilon now, epsilon after k releases); k is at most `wanted`.
    """
    def fresh():
        acc = new_accountant(dp)
        if dp_state is not None:
            acc.load_state_dict(dp_state)
        return acc

    def eps(acc) -> float:
        spent = acc.get_privacy_spent()
        return 0.0 if spent.num_releases == 0 else float(spent.epsilon)

    acc = fresh()
    now = eps(acc)
    event = round_event(dp)
    k, after = 0, now
    while k < wanted:
        acc.compose(event)
        e = eps(acc)
        if e > budget:
            break
        k, after = k + 1, e
    return k, now, after


def ledger_max_epsilon(dp_state: dict | None) -> float | None:
    """The max_epsilon stored in a saved Flower privacy ledger (None if it had no budget)."""
    if not dp_state:
        return None
    value = (dp_state.get("config") or {}).get("max_epsilon")
    return None if value is None else float(value)


def write_budget_note(metrics_dir: str, budget: float, last_round: int, done_before: int,
                      epsilon: float, rounds_requested: int) -> None:
    """dp_budget.json beside rounds.jsonl: the budget, and where the run stops because of it."""
    d = Path(metrics_dir)
    d.mkdir(parents=True, exist_ok=True)
    (d / "dp_budget.json").write_text(json.dumps({
        "max_epsilon": budget, "rounds_requested": rounds_requested,
        "rounds_done_before": done_before, "last_round_allowed": last_round,
        "epsilon_at_last_round_allowed": epsilon,
        "stopped_by_budget": last_round < rounds_requested, "written": time.time(),
    }, indent=1) + "\n")


class CommsFedAvg(Strategy):
    """FedAvg plus FedFleet's measurements, optionally with central differential privacy.

    The measuring layer wraps the aggregation strategy rather than subclassing it:
    inner = FedAvg, or DifferentialPrivacyClientSideFixedClipping(FedAvg) when dp is set.
    Flower's privacy accountant only accepts plain FedAvg inside its DP wrapper, and the
    checkpoint must hold the noised model that is actually released, so the logging,
    compression decoding and checkpointing happen out here, around the inner strategy.

    dp = {"noise_multiplier", "clip_norm", "sites", "delta", "mode"} or None. Sites clip their
    own update to clip_norm (fedfleet/client_app.py).
    mode "central" (default): the wrapper adds Gaussian noise of standard deviation
    noise_multiplier * clip_norm / sites to the averaged model, and the accountant
    (noise_multiplier > 0) tracks epsilon at the given delta. Accounting needs exactly
    `sites` replies in every round, so a DP run tolerates no dropouts.
    mode "local": each site also adds noise of standard deviation noise_multiplier *
    clip_norm to its own update before sending; the aggregator averages with equal weights
    and adds nothing. The accountant tracks each site's own epsilon (accounting_params),
    composing one release per round in which any site replied: an upper bound for every
    site, since a site that missed a round released nothing in it.
    """

    def __init__(self, metrics_dir: str, head_only: bool, round_offset: int = 0, task: str = "radioml-vit",
                 spec_hash: str | None = None, evaluated_by_sites: bool = False,
                 rates: dict | None = None, compression: str = "none", dp: dict | None = None,
                 dp_state: dict | None = None, min_replies: int = 1, **kwargs) -> None:
        super().__init__()
        # Fewest successful replies a round may be aggregated from. Below it the round is
        # logged but not aggregated, and the previous global model is kept (Flower's start()
        # keeps its arrays when aggregate_train returns None). Without this, FedAvg averages
        # whatever arrives, so a round with one reply makes that one site's model the global
        # model and, outside SecAgg+, publishes its update as is.
        self.min_replies = max(1, int(min_replies))
        kwargs.setdefault("train_metrics_aggr_fn", aggregate_train_metrics)
        if dp:
            kwargs["weighted_by_key"] = DP_WEIGHT_KEY
        fedavg = FedAvg(**kwargs)
        self.dp = dp
        self.accountant = None
        self.local_dp = bool(dp) and str(dp.get("mode", "central")) == "local"
        if dp:
            if dp["noise_multiplier"] > 0:
                # max_epsilon is Flower's own budget: its DP wrapper raises PrivacyBudgetExhausted
                # before a release that would pass it, and the saved ledger keeps it, so a resumed
                # run must use the same value (Flower refuses a ledger with another config).
                self.accountant = new_accountant(dp)
                if dp_state is not None:
                    # Resumed run: continue the privacy ledger of the rounds already released.
                    # Raises ValueError if delta or the number of sites changed since then.
                    self.accountant.load_state_dict(dp_state)
            elif dp_state is not None:
                raise ValueError("this run's earlier rounds were accounted with noise; "
                                 "resuming it with noise multiplier 0 would release unaccounted models")
            if self.local_dp:
                # The noise is already in every update; the aggregator only averages.
                self.inner: Strategy = fedavg
            else:
                self.inner = DifferentialPrivacyClientSideFixedClipping(
                    fedavg, float(dp["noise_multiplier"]), float(dp["clip_norm"]), int(dp["sites"]),
                    accountant=self.accountant)
        else:
            self.inner = fedavg
        # Rate card for cost per round (fedfleet/cost.py); None = no cost columns.
        self.rates = rates
        self._last_ts: float | None = None   # timestamp of the previous row (round wall time)
        # Rounds already done before a resume. Flower always counts from 1, so every round
        # number written to the metrics file and the checkpoint adds this offset.
        self.round_offset = round_offset
        self.dir = Path(metrics_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.metrics_file = self.dir / "rounds.jsonl"
        self.head_only = head_only
        self.task = task
        self.spec_hash = spec_hash
        self.evaluated_by_sites = evaluated_by_sites
        self.compression = compression
        self._sent_arrays: ArrayRecord | None = None   # what this round sent (to decode updates)
        self._row: dict = {}
        self._t0 = 0.0
        self._sent: dict[int, float] = {}   # node id -> when its instruction was created

    def summary(self) -> None:
        self.inner.summary()

    # ---------------------------------------------------------------- training
    def configure_train(self, server_round: int, arrays: ArrayRecord,
                        config: ConfigRecord, grid: Grid) -> Iterable[Message]:
        messages = list(self.inner.configure_train(server_round, arrays, config, grid))
        payload = arrays.count_bytes()
        self._sent_arrays = arrays
        online = len(list(grid.get_node_ids()))
        self.max_seen = max(getattr(self, "max_seen", 0), online)
        self._sent = {m.metadata.dst_node_id: m.metadata.created_at for m in messages}
        self._t0 = time.perf_counter()
        self._row = {
            "round": server_round + self.round_offset,
            "mode": "head-only" if self.head_only else "full-model", "task": self.task,
            **({"spec": self.spec_hash} if self.spec_hash else {}),
            **({"eval_basis": "sites"} if self.evaluated_by_sites else {}),
            "compression": self.compression,
            "nodes_online": online,
            "nodes_registered": self.max_seen,
            "nodes_asked": len(messages),
            "bytes_per_update": payload,
            "bytes_down": payload * len(messages),
        }
        return messages

    def aggregate_train(self, server_round: int, replies: Iterable[Message]):
        replies = list(replies)
        ok = [m for m in replies if not m.has_error()]
        self._row.update({
            "nodes_replied": len(ok),
            "nodes_dropped": self._row.get("nodes_asked", 0) - len(ok),
            "bytes_up": sum(m.content["arrays"].count_bytes() for m in ok),   # as sent (compressed)
            "train_round_seconds": round(time.perf_counter() - self._t0, 3),
            "sites": self._site_rows(ok),
            "nodes_missing": sorted(set(self._sent) - {m.metadata.src_node_id for m in ok}),
        })
        # Errors the SuperLink creates itself (for example "Node Unavailable" when a site
        # stops sending heartbeats) come from the SuperLink's own id, not the failed site's,
        # so only a sender that was actually asked is named; the failed site is always the
        # one listed in nodes_missing.
        errors = [{"node": m.metadata.src_node_id if m.metadata.src_node_id in self._sent else None,
                   "code": int(m.error.code), "reason": str(m.error.reason)[:200]}
                  for m in replies if m.has_error()]
        if errors:
            self._row["errors"] = errors
        # Compressed updates are decoded into full weights here, after their size was counted,
        # so FedAvg averages weights exactly as in the uncompressed case.
        for m in ok:
            decode_content(m.content, self._sent_arrays)
        if self.local_dp and self.accountant is not None and ok:
            # Under local DP the sites have released their noised updates by sending them,
            # whether or not this round is aggregated: account before deciding.
            self.accountant.compose(round_event(self.dp))
        if len(ok) < self.min_replies:
            # Nothing reaches the inner strategy, so under DP no noise is drawn and no privacy
            # is spent for this round.
            self._row["skipped"] = f"{len(ok)} of the {self.min_replies} replies required"
            arrays, metrics = None, None
        else:
            arrays, metrics = self.inner.aggregate_train(server_round, replies)
        self._row["aggregated"] = arrays is not None
        if metrics is not None:
            self._row["train_loss"] = metrics.get("train_loss")
        if self.dp:
            if self.accountant is None:
                spent = None
            elif self.local_dp:
                spent = self.accountant.get_privacy_spent()
            else:
                spent = self.inner.privacy_spent()
            self._row["dp"] = {
                "mode": "local" if self.local_dp else "central",
                "noise_multiplier": float(self.dp["noise_multiplier"]),
                "clip_norm": float(self.dp["clip_norm"]),
                "sites": int(self.dp["sites"]),
                "delta": float(self.dp["delta"]),
                "epsilon": None if spent is None else float(spent.epsilon),
                "max_epsilon": self.dp.get("max_epsilon"),
                "releases": None if spent is None else int(spent.num_releases),
                "aggregated": arrays is not None,
            }
        if arrays is not None:
            self._checkpoint(server_round + self.round_offset, arrays)   # the released (noised) model
        return arrays, metrics

    # ---------------------------------------------------------------- evaluation
    def configure_evaluate(self, server_round: int, arrays: ArrayRecord,
                           config: ConfigRecord, grid: Grid) -> Iterable[Message]:
        return self.inner.configure_evaluate(server_round, arrays, config, grid)

    def aggregate_evaluate(self, server_round: int, replies: Iterable[Message]) -> MetricRecord | None:
        metrics = self.inner.aggregate_evaluate(server_round, replies)
        if metrics is not None:
            self._row["eval_acc"] = metrics.get("eval_acc")
            self._row["eval_loss"] = metrics.get("eval_loss")
        return metrics  # the row is written after the server-side evaluation (log_global)

    def site_eval_result(self) -> tuple[float | None, float | None]:
        """This round's accuracy and loss from the sites' own test splits (weighted)."""
        return self._row.get("eval_acc"), self._row.get("eval_loss")

    # ---------------------------------------------------------------- global eval
    def log_global(self, server_round: int, acc: float, loss: float) -> None:
        """Record accuracy on the fixed public test set (round 0 = before training)."""
        if server_round == 0:
            if self.round_offset:
                # After a resume this is the restored model, not a new round: log it as an
                # event without a "round" key so it can never be mistaken for a training round.
                row = {"event": "resumed", "resumed_from_round": self.round_offset,
                       "global_acc": acc, "global_loss": loss, "timestamp": time.time()}
                print(f"[FedFleet] resumed from round {self.round_offset}: global_acc={acc:.4f}")
            else:
                row = {"round": 0, "global_acc": acc, "global_loss": loss,
                       "timestamp": time.time()}
                print(f"[FedFleet] round 0: global_acc={acc:.4f}")
            with self.metrics_file.open("a") as f:
                f.write(json.dumps(row) + "\n")
            self._last_ts = row["timestamp"]
            return
        self._row["global_acc"] = acc
        self._row["global_loss"] = loss
        self._flush()

    # ---------------------------------------------------------------- helpers
    def _site_rows(self, ok: list[Message]) -> list[dict]:
        rows = []
        for m in ok:
            rec = next(iter(m.content.metric_records.values()), None) or {}
            node = m.metadata.src_node_id
            sent = self._sent.get(node)
            site = rec.get("site")
            rows.append({
                "site": None if site is None or int(site) < 0 else int(site),   # -1: a joined site
                "node": node,
                "num_examples": None if rec.get("num-examples") is None else int(rec["num-examples"]),
                "train_loss": rec.get("train_loss"),
                "setup_seconds": _seconds(rec.get("setup_seconds")),
                "train_seconds": _seconds(rec.get("train_seconds")),
                "bytes_up": None if rec.get("bytes_up") is None else int(rec["bytes_up"]),
                "ef_residual": None if rec.get("ef_residual") is None else int(rec["ef_residual"]),
                "update_norm": None if rec.get("update_norm") is None else round(float(rec["update_norm"]), 6),
                "clipped": None if rec.get("clipped") is None else int(rec["clipped"]),
                "turnaround_seconds": None if sent is None else round(m.metadata.created_at - sent, 3),
            })
        rows.sort(key=lambda r: (r["site"] is None, r["site"] if r["site"] is not None else 0, r["node"]))
        return rows

    def dp_state_json(self) -> str | None:
        return None if self.accountant is None else json.dumps(self.accountant.state_dict())

    def _checkpoint(self, server_round: int, arrays: ArrayRecord) -> None:
        state = {"round": server_round, "head_only": self.head_only, "task": self.task, "spec": self.spec_hash,
                 "state_dict": arrays.to_torch_state_dict(),
                 # The privacy ledger travels with the model it describes, so a resumed DP run
                 # keeps counting epsilon instead of restarting from zero (JSON text: plain data).
                 "dp_accountant": self.dp_state_json(),
                 "dp_mode": ("local" if self.local_dp else "central") if self.dp else None}
        # Write to a temporary file, then rename: a crash in the middle of saving can
        # never leave a half-written latest_checkpoint.pt behind.
        tmp = self.dir / "latest_checkpoint.pt.tmp"
        torch.save(state, tmp)
        os.replace(tmp, self.dir / "latest_checkpoint.pt")

    def _flush(self) -> None:
        if not self._row:
            return
        now = time.time()
        self._row["timestamp"] = now
        if self.rates is not None:
            wall = None if self._last_ts is None else now - self._last_ts
            c = round_cost(self._row, self.rates, wall)
            self._row["cost"] = {k: c[k] for k in (
                "wall_seconds", "provider_usd", "provider_storage_usd", "customer_usd", "customer_busy_usd",
                "total_usd")}
        self._last_ts = now
        with self.metrics_file.open("a") as f:
            f.write(json.dumps(self._row) + "\n")
        r = self._row
        fmt = lambda v: "n/a" if v is None else f"{v:.4f}"
        print(
            f"[FedFleet] round {r['round']}: {r.get('nodes_online')}/{r.get('nodes_registered')} sites online, "
            f"{r.get('nodes_replied')}/{r.get('nodes_asked')} replied, "
            f"{r['bytes_per_update']:,} B per update, {r.get('bytes_up', 0):,} B up "
            f"({r.get('compression', 'none')}), "
            f"{r.get('train_round_seconds')} s, global_acc={fmt(r.get('global_acc'))}, "
            f"site_acc={fmt(r.get('eval_acc'))}"
        )
        for s in r.get("sites", []):
            name = f"site {s['site']}" if s["site"] is not None else f"node {s['node']}"
            n = f"{s['num_examples']:,}" if s["num_examples"] is not None else "(private)"
            print(f"[FedFleet]   {name}: {n} samples, setup {s['setup_seconds']} s, "
                  f"train {s['train_seconds']} s, turnaround "
                  + ("n/a" if s.get("turnaround_seconds") is None else f"{s['turnaround_seconds']} s"))
        reasons = {e.get("node"): e.get("reason") for e in r.get("errors", [])}
        for node in r.get("nodes_missing", []):
            why = reasons.get(node)
            print(f"[FedFleet]   no reply from node {node}" + (f": {why}" if why else ""))
        if r.get("skipped"):
            print(f"[FedFleet]   not aggregated: {r['skipped']}; the previous global model is kept")
        if "dp" in r:
            d = r["dp"]
            per_site = " per site (local DP)" if d.get("mode") == "local" else ""
            eps = ("not accounted (no noise)" if d["epsilon"] is None
                   else f"epsilon {d['epsilon']:.3g}{per_site} at delta {d['delta']:g}")
            print(f"[FedFleet]   privacy: noise {d['noise_multiplier']}, clip {d['clip_norm']}, {eps}")
        if "cost" in r:
            c = r["cost"]
            print(f"[FedFleet]   cost (list, before free tiers): provider ${c['provider_usd']:.6f}, "
                  f"customer ${c['customer_usd']:.6f}, total ${c['total_usd']:.6f} "
                  f"over {c['wall_seconds']} s")
        self._row = {}
