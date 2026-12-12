"""FedFleet control API (WBS 11.1): what the console and the CLI scripts use.

Runs on the Oracle aggregator VM, bound to 127.0.0.1 only. The public way in is the
Cloudflare Worker gateway (deploy/gateway/), which checks the caller's token and rate limit,
then forwards here through an outbound-only tunnel with a second, shared origin key. So
neither the tunnel nor anyone on the VM's network can call this API without that key.

    GET  /healthz            liveness, no key needed (the tunnel's health check)
    GET  /whoami             who the gateway says is calling, and their role

Roles (FEDFLEET_ROLES, default /etc/fedfleet/roles.json, {"operators": ["person@example.com",
"service:<Access service token client id>"]}): operators start and stop runs, approve descriptions and
joins, remove sites and power the Azure site; every other signed-in caller is a member, who can
see everything, submit descriptions and ask to join. No file: every caller is an operator (single
account). A file that cannot be read or parsed: nobody is an operator until it is fixed (fails
closed). The file is read on every request, so edits need no restart. The caller is X-FedFleet-User, set by the
gateway from its Cloudflare Access sign-in (or the shared token's fingerprint) and trusted only
with the origin key; a local caller on the aggregator (watchdog, controller) sends none and is
"system". Without a roles file every caller is an operator, as before (single-account mode).
    GET  /status             aggregator, monitoring and backup services; the latest run
    GET  /runs               every run: rounds, accuracy, resumes, dropouts, cost
    GET  /runs/{name}        one run, with per-round detail
    POST /runs               start a federation run with allow-listed settings, or resume one
                             ("resume": true: continue an existing folder from its checkpoint,
                             e.g. one restored from the Blob backup by scripts/restore_run.sh)
    POST /runs/{name}/stop   stop a run started here (flwr stop), or take it out of the queue;
                             its checkpoint stays, so it can be resumed later
    GET  /tasks              what a run can train (fedfleet/tasks/), and whether the aggregator
                             has each task's data
    GET  /sites              the sites the aggregator knows, online or not, and the Azure site's
                             power state as the elasticity controller last saw it
    GET  /overview           /status, /sites and every run with its live state, in one call (the
                             console polls this)
    GET  /estimate           time, traffic and cost of a planned run, from earlier runs of the
                             same kind (never a guess: "basis": "none" when there is no such run)
    POST /specs              submit a model description (fedfleet/spec.py): checked, sized and
                             stored by its hash; nothing in it is ever run as code
    GET  /specs[/{hash}]     stored descriptions, their status, layers and canonical JSON (what a
                             site owner downloads to review and approve on the site)
    POST /specs/{hash}/approve|reject   the operator's decision; only approved descriptions can
                             be used in a run, and each site still approves them itself
    POST /joins              a site asks to join: its name, its public key (made on the site; the
                             private key never leaves it) and its data residency (apac or eu)
    GET  /joins              join requests and their status
    POST /joins/{id}/approve register the site's key with Flower and return its startup kit
                             (CA certificate, aggregator address, a one-time Tailscale key with
                             tag:guest-site): shown once, never stored
    POST /joins/{id}/reject
    POST /sites/{name}/remove  unregister a joined site's key; it can no longer connect
    POST /operations/site2   ask the elasticity controller to start or deallocate the Azure site
                             ({"action": "start"|"stop", "confirm": "site2"}); the daily VM budget
                             and "never during a run" rules are the controller's, and apply

Settings come from the environment (systemd EnvironmentFile, mode 600):
    FEDFLEET_ORIGIN_KEY   required; the gateway sends it as X-FedFleet-Origin-Key
    FEDFLEET_DIR          default ~/fedfleet (the project, its venv and data on this VM)
    FEDFLEET_CONNECTION   default fedfleet-vm (the [superlink.*] entry in ~/.flwr/config.toml)
    FEDFLEET_AUDIT        default ~/fedfleet-audit/audit.jsonl: one JSON line per change, and per
                          request refused or failed (who, what, outcome); the gateway supplies
                          the caller's address, client and a fingerprint of the token used,
                          never the token. Backed up to Blob, never rotated.
                          Successful reads go to reads.jsonl beside it: the console polls every
                          few seconds, so they are kept apart, rotated at 20 MB (3 old files kept)
                          and not backed up
    FEDFLEET_PROMETHEUS   default http://100.69.230.89:9090 (rebuild/install.sh writes the new
                          address into the environment file)
Costs are list prices before free tiers and credits, from deploy/rates.toml.
"""
from __future__ import annotations

import contextlib
import hmac
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from typing import Literal

from pydantic import BaseModel, Field

HOME = Path.home()
DIR = Path(os.environ.get("FEDFLEET_DIR", str(HOME / "fedfleet"))).expanduser()
CONNECTION = os.environ.get("FEDFLEET_CONNECTION", "fedfleet-vm")
SERVICES = ("fedfleet-superlink", "fedfleet-exporter", "fedfleet-backup", "prometheus", "grafana-server",
            "fedfleet-watchdog.timer", "fedfleet-elastic")
RUN_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")

# The run summary and cost code is shared with the Azure Function round report.
sys.path.insert(0, str(DIR))
sys.path.insert(0, str(DIR / "deploy" / "azure_function"))
from fedfleet.cost import load_rates, run_costs  # noqa: E402
from fedfleet.spec import SpecError, check as check_spec  # noqa: E402  (no PyTorch import)
from fedfleet.tasks import DEFAULT_TASK, TASKS, catalog  # noqa: E402  (no PyTorch import)
from fedfleet_report import parse_rows, summarize  # noqa: E402

@contextlib.asynccontextmanager
async def _lifespan(_app):
    if FLWR_REFRESH_S > 0:
        threading.Thread(target=_flwr_refresher, name="flwr-refresh", daemon=True).start()
    yield


app = FastAPI(title="FedFleet control API", version="0.2.0", lifespan=_lifespan,
              description="Status, sites, tasks, runs and cost of the FedFleet federation; starts and "
                          "stops runs.")

AUDIT = Path(os.environ.get("FEDFLEET_AUDIT", str(HOME / "fedfleet-audit" / "audit.jsonl"))).expanduser()
ELASTIC_DIR = Path(os.environ.get("FEDFLEET_ELASTIC_DIR", str(HOME / "fedfleet-elastic"))).expanduser()
SPECS_DIR = Path(os.environ.get("FEDFLEET_SPECS", str(HOME / "fedfleet-specs"))).expanduser()
SITES_DIR = Path(os.environ.get("FEDFLEET_SITES", str(HOME / "fedfleet-sites"))).expanduser()
# How a joined site reaches the aggregator: its Tailscale name (in the TLS certificate) and port.
SITE_SUPERLINK = os.environ.get("FEDFLEET_SITE_SUPERLINK", "fedfleet-agg:9092")
HASH = re.compile(r"^[0-9a-f]{64}$")


READS = AUDIT.with_name("reads.jsonl")
READS_MAX = int(os.environ.get("FEDFLEET_READS_MAX_BYTES", str(20_000_000)))


def _rotate(path: Path, keep: int = 3) -> None:
    """reads.jsonl -> reads.jsonl.1 -> ... -> reads.jsonl.<keep>, the oldest dropped."""
    for i in range(keep - 1, 0, -1):
        older = path.with_name(f"{path.name}.{i}")
        if older.exists():
            older.replace(path.with_name(f"{path.name}.{i + 1}"))
    path.replace(path.with_name(f"{path.name}.1"))


def _audit(entry: dict) -> None:
    """Append one line to the audit log, or to the reads log for a successful read.
    A failure to write is reported, never fatal."""
    read = entry.get("method") in ("GET", "HEAD") and (entry.get("status") or 500) < 400
    path = READS if read else AUDIT
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if read and path.exists() and path.stat().st_size > READS_MAX:
            _rotate(path)
        with path.open("a") as f:
            f.write(json.dumps(entry) + "\n")
    except OSError as e:
        print(f"audit log not written: {e}", file=sys.stderr)


@app.middleware("http")
async def audit_requests(request: Request, call_next):
    """Record every request except /healthz: when, who (as the gateway saw them), what, outcome.

    Caller details come from headers the gateway sets; they count only when the request also
    carried the right origin key, so a caller that bypassed the gateway cannot fake them."""
    t0 = time.time()
    response = await call_next(request)
    if request.url.path == "/healthz":
        return response
    try:   # the audit log must never break a request
        want = os.environ.get("FEDFLEET_ORIGIN_KEY", "")
        via_gateway = bool(want) and hmac.compare_digest(
            request.headers.get("x-fedfleet-origin-key", "").encode(), want.encode())
        h = request.headers
        agent = h.get("x-fedfleet-client-agent") if via_gateway else h.get("user-agent")
        entry = {
            "time": round(t0, 3), "method": request.method, "path": request.url.path,
            "status": response.status_code, "via_gateway": via_gateway,
            "client_ip": h.get("x-fedfleet-client-ip") if via_gateway else (request.client.host if request.client else None),
            "client_agent": (agent or "")[:200] or None,
            "token_id": h.get("x-fedfleet-token-id") if via_gateway else None,
            "user": (h.get("x-fedfleet-user") or None) if via_gateway else None,
            "ms": round((time.time() - t0) * 1000),
        }
        entry.update(getattr(request.state, "audit", None) or {})
        _audit(entry)
    except Exception as e:  # noqa: BLE001
        print(f"audit log not written: {e!r}", file=sys.stderr)
    return response


def require_key(x_fedfleet_origin_key: str = Header(default="")) -> None:
    want = os.environ.get("FEDFLEET_ORIGIN_KEY", "")
    if not want:
        raise HTTPException(503, "FEDFLEET_ORIGIN_KEY is not set on the server")
    if not hmac.compare_digest(x_fedfleet_origin_key.encode(), want.encode()):
        raise HTTPException(401, "missing or wrong origin key")


ROLES_FILE = Path(os.environ.get("FEDFLEET_ROLES", "/etc/fedfleet/roles.json"))


def _caller(request: Request) -> str:
    """Who is calling: the gateway's verified identity, or "system" for a local service."""
    return (request.headers.get("x-fedfleet-user") or "").strip()[:200] or "system"


def _roles() -> dict | None:
    """None only when there is no roles file (single-account mode: every caller an operator).
    A file that exists but cannot be read or parsed fails closed: no operators until it is fixed,
    so a typo or wrong permissions never turns every signed-in person into an operator. Not being
    allowed to look in its folder (exists() raises PermissionError) also fails closed: the folder
    must be searchable by the API's user (0755, as rebuild/install.sh makes it)."""
    try:
        if not ROLES_FILE.exists():
            return None
        r = json.loads(ROLES_FILE.read_text())
        if isinstance(r, dict) and isinstance(r.get("operators", []), list):
            return r
        print(f"{ROLES_FILE}: expected {{\"operators\": [...]}}; nobody is an operator", file=sys.stderr)
    except (OSError, json.JSONDecodeError) as e:
        print(f"{ROLES_FILE} unusable ({e}); nobody is an operator", file=sys.stderr)
    return {"operators": []}


def _role(user: str) -> str:
    roles = _roles()
    if roles is None or user == "system":
        return "operator"           # single-account mode, or a service on the aggregator itself
    ops = {str(x).lower() for x in roles.get("operators", [])}
    return "operator" if user.lower() in ops else "member"


def require_operator(request: Request, x_fedfleet_origin_key: str = Header(default="")) -> None:
    require_key(x_fedfleet_origin_key)
    user = _caller(request)
    if _role(user) != "operator":
        raise HTTPException(403, f"this needs the operator role; you are signed in as {user}")


def _rates():
    try:
        return load_rates(DIR / "deploy" / "rates.toml")
    except (OSError, ValueError):
        return None


def _run_files() -> dict[str, Path]:
    """Run name (folder path under home) -> its rounds.jsonl, as the exporter and backup see them."""
    found = {}
    for pattern in ("fedfleet-runs*/rounds.jsonl", "fedfleet-runs*/*/rounds.jsonl"):
        for p in HOME.glob(pattern):
            found[str(p.parent.relative_to(HOME))] = p
    return found


def _summary(name: str, path: Path, detail: bool = False) -> dict:
    rows, bad = _rows(path)
    rates = _rates()
    out = summarize(rows, detail=detail, rates=rates, costing=run_costs if rates else None)
    return {"run": name, "bad_lines": bad, **out}


# Run files are read on every console refresh (about 150 of them on the live aggregator), but a
# finished run's file never changes: parsed rows are kept until the file's size or modification
# time changes. Callers must not modify the rows they get (none do).
_rows_cache: dict[str, tuple[int, int, list, int]] = {}
_rows_lock = threading.Lock()


def _rows(path: Path) -> tuple[list[dict], int]:
    try:
        st = path.stat()
    except OSError:
        return [], 0
    with _rows_lock:
        hit = _rows_cache.get(str(path))
        if hit and hit[0] == st.st_mtime_ns and hit[1] == st.st_size:
            return hit[2], hit[3]
    rows, bad = parse_rows(path.read_text(errors="replace"))
    with _rows_lock:
        _rows_cache[str(path)] = (st.st_mtime_ns, st.st_size, rows, bad)
    return rows, bad


def _service_states(names: list[str]) -> dict[str, str]:
    """systemctl is-active for every name in one call (it prints one line per unit, in order)."""
    try:
        r = subprocess.run(["systemctl", "is-active", *names], capture_output=True, text=True, timeout=5)
        states = r.stdout.split()
        if len(states) == len(names):
            return dict(zip(names, states))
    except (OSError, subprocess.TimeoutExpired):
        pass
    return {n: "unknown" for n in names}


def _service_state(name: str) -> str:
    try:
        r = subprocess.run(["systemctl", "is-active", name], capture_output=True, text=True, timeout=5)
        return r.stdout.strip() or "unknown"
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"


@app.get("/healthz")
def healthz() -> dict:
    return {"ok": True}


@app.get("/whoami", dependencies=[Depends(require_key)])
def whoami(request: Request) -> dict:
    user = _caller(request)
    return {"user": user, "role": _role(user),
            "mode": "single-account" if _roles() is None else "roles"}


@app.get("/status", dependencies=[Depends(require_key)])
def status() -> dict:
    runs = _run_files()
    latest = max(runs.items(), key=lambda kv: kv[1].stat().st_mtime, default=None)
    last = None
    if latest:
        rows, _ = _rows(latest[1])
        train = [r for r in rows if isinstance(r.get("round"), int) and r["round"] >= 1]
        last = {"run": latest[0], "round": None}
        if train:
            r = train[-1]
            ts = r.get("timestamp")
            last.update({"round": r["round"], "global_acc": r.get("global_acc"),
                         "sites_online": r.get("nodes_online"), "sites_replied": r.get("nodes_replied"),
                         "sites_asked": r.get("nodes_asked"), "timestamp": ts,
                         "age_seconds": round(time.time() - ts, 1) if ts else None})
    queue = []
    for f in sorted((ELASTIC_DIR / "queue").glob("*.json")):
        try:
            e = json.loads(f.read_text())
            queue.append({"run": f.stem, "queued_at": e.get("queued_at"),
                          "needed": e.get("request", {}).get("min_nodes")})
        except (OSError, json.JSONDecodeError):
            continue
    elastic = None
    try:
        st = json.loads((ELASTIC_DIR / "state.json").read_text())
        elastic = {k: st.get(k) for k in ("vm_power", "started_by_controller", "vm_minutes_today",
                                          "budget_minutes_per_day", "last_action")}
    except (OSError, json.JSONDecodeError):
        pass
    return {"services": _service_states(list(SERVICES)), "runs": len(runs), "latest_round": last,
            "queue": queue, "elastic": elastic,
            "note": "Costs are list prices before free tiers and credits."}


@app.get("/runs", dependencies=[Depends(require_key)])
def runs() -> dict:
    out = [_summary(n, p) for n, p in _run_files().items()]
    out.sort(key=lambda r: r.get("last_timestamp") or 0, reverse=True)
    return {"runs": out, "note": "Costs are list prices before free tiers and credits."}


@app.get("/runs/{name:path}", dependencies=[Depends(require_key)])
def run(name: str) -> dict:
    path = _run_files().get(name)
    if path is None:
        raise HTTPException(404, "no such run")
    return _summary(name, path, detail=True)


class RunRequest(BaseModel):
    name: str = Field(description="new run name: lower-case letters, digits and hyphens; "
                                  "metrics go to ~/fedfleet-runs-<name>")
    task: str = Field(DEFAULT_TASK, description="what to train: a task from GET /tasks")
    spec_hash: str = Field("", pattern=r"^([0-9a-f]{64})?$", description="task model-spec: the hash of "
                           "an approved description from GET /specs")
    dataset: str = Field("", pattern=r"^[A-Za-z0-9_-]{0,40}$", description="task model-spec: the dataset "
                         "name each site looks up in its own policy file")
    queue_if_busy: bool = Field(False, description="if another run is in progress, queue this one (the "
                                "elasticity controller starts it when that run ends) instead of refusing")
    rounds: int = Field(5, ge=1, le=20)
    min_nodes: int = Field(3, ge=1, le=3)
    round_timeout: float = Field(600.0, ge=30.0, le=900.0)
    head_only: bool = True
    compression: Literal["none", "int8", "topk", "topk-int8"] = "none"
    topk_ratio: float = Field(0.1, gt=0.0, le=1.0)
    error_feedback: bool = True
    seed: int = Field(-1, ge=-1, le=1_000_000)
    dp: bool = False
    dp_mode: Literal["central", "local"] = Field("central", description="central: the aggregator adds the "
                                                 "noise; local: each site adds its own (epsilon per site)")
    dp_noise_multiplier: float = Field(1.0, ge=0.0, le=10.0)
    dp_clip_norm: float = Field(1.5, gt=0.0, le=100.0)
    dp_delta: float = Field(1e-5, gt=0.0, lt=1.0)
    dp_max_epsilon: float = Field(0.0, ge=0.0, le=1e6, description="Flower's max_epsilon: > 0 stops the run "
                                     "before a round would take epsilon past it; needs dp and noise above 0; "
                                     "fixed for the life of a run")
    secagg: bool = Field(False, description="secure aggregation (SecAgg+); works with dp, not with compression")
    chaos_secagg_drop: str = Field("", pattern=r"^([0-9]{1,2}:[0-9]{1,4})?$",
                                   description="drill only, needs secagg: '<site>:<round>' makes that site "
                                               "drop out of that round after sharing its keys; empty = off")
    wait_for_sites: bool = Field(False, description="if too few sites are online, queue the run instead of "
                                                    "refusing it; the elasticity controller starts the Azure "
                                                    "site and starts the run once enough sites are online")
    auto_resume: bool = Field(True, description="let the aggregator's watchdog resume this run by itself if the "
                                                 "aggregator crashes (Flower then marks it failed for lack of heartbeat)")
    resume: bool = Field(False, description="continue fedfleet-runs-<name> from its latest_checkpoint.pt; "
                                             "rounds is then the total to reach, not the number to add")


ACTIVE = ("pending", "starting", "running")

# Where each task's data is, as run config. "~" is each machine's own home: data-path is read on
# every site (and on the aggregator for a task whose public test set comes from the same file).
TASK_DATA = {
    "radioml-vit": {"data-path": "~/fedfleet/data/RML2016.10a_dict.pkl",            # each site
                    "public-data-path": "~/fedfleet/data/radioml_public_test.pt",  # aggregator
                    "backbone-path": "~/fedfleet/backbone.pt"},
    "cifar10-cnn": {"data-path": "~/fedfleet-data/cifar-10-python.tar.gz",         # both
                    "public-data-path": "", "backbone-path": ""},
    # Each site's own dataset, named by the run and looked up in the site's policy file.
    "model-spec": {"data-path": "", "public-data-path": "", "backbone-path": ""},
}
# The file the aggregator itself reads for each task (its fixed test set).
AGGREGATOR_DATA = {"radioml-vit": "fedfleet/data/radioml_public_test.pt",
                   "cifar10-cnn": "fedfleet-data/cifar-10-python.tar.gz",
                   "model-spec": None}    # optional ~/fedfleet-data/<dataset>-test.npz per dataset


def _tasks() -> dict[str, dict]:
    return {t["name"]: t for t in catalog()}


def _effective_head_only(req) -> bool:
    """Head-only only for a task that has a frozen part; any other task exchanges everything."""
    return bool(req.head_only) and bool(_tasks()[req.task]["supports_head_only"])


def _flwr_json(*args: str) -> dict:
    """Run `flwr <args> <connection> --format json` on this machine and parse its output."""
    cmd = [str(DIR / ".venv" / "bin" / "flwr"), *args, CONNECTION, "--format", "json"]
    r = subprocess.run(cmd, cwd=Path.home(), capture_output=True, text=True, timeout=30)
    return json.loads(r.stdout)


# Each flwr call starts a Python process (1 to 1.5 s on the Oracle A1), and /overview needs two
# (runs and sites): 3.5 s per refresh, measured live on 12 Dec 2026. So while anyone is reading
# (a request in the last READ_ACTIVE_S), a background thread keeps both answers at most
# FLWR_REFRESH_S old and requests never wait for Flower. Anything that decides whether a run may
# start or stop asks Flower afresh; starting or stopping a run clears the cache, and a refresh
# that began before the clear is thrown away (_flwr_gen), so a new run is never shown missing.
FLWR_CACHE_S = float(os.environ.get("FEDFLEET_FLWR_CACHE_S", "15"))
FLWR_REFRESH_S = float(os.environ.get("FEDFLEET_FLWR_REFRESH_S", "10"))    # 0: no background refresh
# An answer older than FLWR_CACHE_S but younger than this is still shown (with one refresh started
# behind it) rather than making the request wait: what the 12 Dec 2026 stress level needed.
FLWR_STALE_S = float(os.environ.get("FEDFLEET_FLWR_STALE_S", "120"))
FLWR_WAIT_S = 40          # longest a request waits for another request's flwr call
READ_ACTIVE_S = 60
_flwr_cache: dict[tuple, tuple[float, dict]] = {}
_flwr_cache_lock = threading.Lock()
_flwr_inflight: dict[tuple, threading.Event] = {}
_flwr_gen = 0
_last_read = float("-inf")   # monotonic time; never read yet (0 would count as "recent" just after boot)
# One flwr call per question at a time. Under load each call slows down (100 console users on
# 12 Dec 2026: CPU at 100%); without this, every request that found the cache expired started its
# own flwr process (about 100-200 MB each), which slowed the next calls further: the control API
# grew from 106 MB to 1.7 GB and answers took up to 60 s. Now one request (or the refresher) asks
# Flower and the others wait for its answer, or are shown the last one while it is fetched.


def _flwr_store(args: tuple, value: dict, gen: int) -> None:
    with _flwr_cache_lock:
        if gen == _flwr_gen:
            _flwr_cache[args] = (time.monotonic(), value)


def _flwr_fetch(args: tuple, wait: bool = True) -> dict | None:
    """Ask Flower once for `args`, sharing a call already in progress. A request that finds one
    waits for it (wait=True) or returns None at once (wait=False: the refresher, a background
    refresh). Errors reach the caller that made the call; a waiter whose call failed raises too."""
    with _flwr_cache_lock:
        ev = _flwr_inflight.get(args)
        leader = ev is None
        if leader:
            ev = _flwr_inflight[args] = threading.Event()
            gen = _flwr_gen
    if not leader:
        if not wait:
            return None
        ev.wait(FLWR_WAIT_S)
        with _flwr_cache_lock:
            hit = _flwr_cache.get(args)
        if hit is None:
            raise RuntimeError("Flower did not answer")
        return hit[1]
    try:
        value = _flwr_json(*args)           # errors are raised, never cached
        _flwr_store(args, value, gen)
        return value
    finally:
        with _flwr_cache_lock:
            _flwr_inflight.pop(args, None)
        ev.set()


def _flwr_refresh_behind(args: tuple) -> None:
    try:
        _flwr_fetch(args, wait=False)
    except Exception:
        pass                                # the next request tries again


def _flwr_cached(*args: str, fresh: bool = False) -> dict:
    global _last_read
    now = time.monotonic()
    with _flwr_cache_lock:
        _last_read = now
        hit = _flwr_cache.get(args)
        age = now - hit[0] if hit else None
        busy = args in _flwr_inflight
        gen = _flwr_gen
    if fresh:                               # deciding something (start or stop a run): ask now
        value = _flwr_json(*args)
        _flwr_store(args, value, gen)
        return value
    if hit and age < FLWR_CACHE_S:
        return hit[1]
    if hit and age < FLWR_STALE_S:          # show the last answer; one refresh behind it
        if not busy:
            threading.Thread(target=_flwr_refresh_behind, args=(args,), daemon=True).start()
        return hit[1]
    return _flwr_fetch(args)


def _flwr_invalidate() -> None:
    global _flwr_gen
    with _flwr_cache_lock:
        _flwr_cache.clear()
        _flwr_gen += 1
    with _shared_lock:
        _shared_cache.clear()


# The console's three polled answers (/overview, /alerts, a run's /metrics) are the same for every
# caller and their data changes every 5 to 10 s at most, yet each request rebuilt them: on 12 Dec
# 2026 the API topped out at about 14 requests a second on the A1's 2 cores, about 23 open console
# tabs (each asks 3 times every 5 s). Each answer is now built at most once every SHARED_S seconds
# and shared, and while one request builds it the others wait for that one instead of building
# their own. Errors (a missing run, Prometheus down) are never kept. Starting or stopping a run
# clears them, with the Flower cache.
SHARED_S = float(os.environ.get("FEDFLEET_SHARED_S", "2"))
_shared_cache: dict[str, tuple[float, dict]] = {}
_shared_inflight: dict[str, threading.Event] = {}
_shared_lock = threading.Lock()


def _shared(key: str, build) -> dict:
    if SHARED_S <= 0:
        return build()
    while True:
        with _shared_lock:
            hit = _shared_cache.get(key)
            if hit and time.monotonic() - hit[0] < SHARED_S:
                return hit[1]
            ev = _shared_inflight.get(key)
            leader = ev is None
            if leader:
                ev = _shared_inflight[key] = threading.Event()
        if leader:
            break
        if not ev.wait(FLWR_WAIT_S):        # the builder is stuck: build it ourselves
            return build()
        with _shared_lock:
            hit = _shared_cache.get(key)
        if hit:                             # built while we waited
            return hit[1]
        # the builder failed: try again (one of the waiters becomes the builder)
    try:
        value = build()
        with _shared_lock:
            _shared_cache[key] = (time.monotonic(), value)
        return value
    finally:
        with _shared_lock:
            _shared_inflight.pop(key, None)
        ev.set()


def _flwr_refresh_once() -> None:
    """Refresh the run and site lists if someone has read recently (no work when nobody looks)."""
    with _flwr_cache_lock:
        idle = time.monotonic() - _last_read > READ_ACTIVE_S
    if idle:
        return
    for args in (("ls",), ("supernode", "ls")):
        _flwr_refresh_behind(args)


def _flwr_refresher() -> None:
    while True:
        time.sleep(FLWR_REFRESH_S)
        _flwr_refresh_once()


def _online_sites(fresh: bool = False) -> int:
    """Sites the aggregator lists as online (current heartbeat)."""
    nodes = _flwr_cached("supernode", "ls", fresh=fresh).get("nodes", [])
    return sum(1 for n in nodes if n.get("status") == "online")


def _run_active(run_id: str) -> bool:
    """Whether Flower still lists this run as pending, starting or running."""
    runs = _flwr_json("ls", "--run-id", str(run_id)).get("runs", [])
    return any(str(r.get("status", "")).split(":")[0] in ACTIVE for r in runs)


def _next_release_exceeds(last_dp: dict, max_epsilon: float) -> tuple[bool, float]:
    """Whether one more DP round would take epsilon past max_epsilon.

    Every FedFleet release composes the same Gaussian event, so the ledger is rebuilt from the
    last row's settings and release count with Flower's own accountant, the check its DP
    wrapper and FedFleet's aggregator apply. Returns (exceeds, epsilon so far)."""
    from flwr.serverapp import NeighboringRelation, PrivacyConfig, RdpAccountant, SamplingMethod
    from flwr.supercore.privacy_accounting import GaussianPrivacyEvent
    # Same event as fedfleet/comms.py accounting_params: local DP accounts each site's own
    # release (multiplier z / 2 for sensitivity 2C, nothing sampled).
    if last_dp.get("mode") == "local":
        n, z = 1, float(last_dp["noise_multiplier"]) / 2.0
    else:
        n, z = int(last_dp["sites"]), float(last_dp["noise_multiplier"])
    acc = RdpAccountant(PrivacyConfig(
        target_delta=float(last_dp["delta"]), population_size=n,
        neighboring_relation=NeighboringRelation.ADD_OR_REMOVE_ONE,
        sampling_method=SamplingMethod.NO_AMPLIFICATION))
    event = GaussianPrivacyEvent(noise_multiplier=z, sample_size=n, population_size=n)
    releases = int(last_dp.get("releases") or 0)
    if releases:
        acc.compose(event, releases)
    spent = float(last_dp.get("epsilon") or 0.0)
    return acc.would_exceed(event, max_epsilon=max_epsilon), spent


def _done_rounds(path: Path) -> tuple[int, dict | None, bool, str, str | None]:
    """Highest round logged in a rounds.jsonl (0 if none; the checkpoint matches it), the
    privacy settings of that round's row (None for a run without DP), whether that round
    used secure aggregation, and its task (rows from before tasks existed: radioml-vit)."""
    done, dp, secagg, task, spec = 0, None, False, DEFAULT_TASK, None
    try:
        for line in path.read_text().splitlines():
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(row.get("round"), int) and row["round"] >= done:
                done, dp, secagg = row["round"], row.get("dp"), "secagg" in row
                task = row.get("task") or task
                spec = row.get("spec")
    except FileNotFoundError:
        pass
    return done, dp, secagg, task, spec


def _run_config(req: RunRequest, metrics_dir: str) -> str:
    head_only = _effective_head_only(req)
    cfg = {
        "task": req.task,
        "num-server-rounds": req.rounds, "min-nodes": req.min_nodes, "round-timeout": req.round_timeout,
        "head-only": head_only, "site-eval": False, "lr": 0.001 if head_only else 0.0005,
        **TASK_DATA[req.task],
        "metrics-dir": metrics_dir,
        "rates-path": str(DIR / "deploy" / "rates.toml"),
        "compression": req.compression, "topk-ratio": req.topk_ratio,
        "error-feedback": req.error_feedback, "seed": req.seed,
        "dp": req.dp, "dp-mode": req.dp_mode, "dp-noise-multiplier": req.dp_noise_multiplier,
        "dp-clip-norm": req.dp_clip_norm, "dp-delta": req.dp_delta,
        "dp-max-epsilon": req.dp_max_epsilon,
        "resume": req.resume, "secagg": req.secagg,
        "chaos-secagg-drop": req.chaos_secagg_drop,
    }

    if req.task == "model-spec":
        stored = _load_spec(req.spec_hash)
        cfg.update({"model-spec": stored["json"], "dataset": req.dataset, "lr": stored["spec"]["lr"]})

    def val(v, key=""):
        if key == "model-spec":
            # A TOML literal string: Flower's run-config parser takes '...' with any character
            # but a single quote, which canonical JSON never contains (class names cannot).
            assert "'" not in v
            return f"'{v}'"
        if isinstance(v, bool):
            return "true" if v else "false"
        if isinstance(v, (int, float)):
            return repr(v)
        return json.dumps(v)
    return " ".join(f"{k}={val(v, k)}" for k, v in cfg.items())


def _other_active_run(folder: Path) -> str | None:
    """A run in progress other than the one in `folder`, from one fresh `flwr ls`: its run folder
    if it was started here, else "run <id>" (started from the flwr CLI, say)."""
    active = {rid for rid, st in _flwr_runs(fresh=True).items()
              if str(st.get("status") or "").split(":")[0] in ACTIVE}
    if not active:
        return None
    names, own = {}, None
    for marker in HOME.glob("fedfleet-runs-*/active_run.json"):
        try:
            rid = str(json.loads(marker.read_text()).get("run_id") or "")
        except (OSError, json.JSONDecodeError):
            continue
        names[rid] = marker.parent.name
        if marker.parent == folder:
            own = rid
    others = sorted(active - {own})
    return (names.get(others[0]) or f"run {others[0]}") if others else None


def _load_spec(h: str) -> dict | None:
    if not HASH.match(h or ""):
        return None
    try:
        return json.loads((SPECS_DIR / f"{h}.json").read_text())
    except (OSError, json.JSONDecodeError):
        return None


# One run request at a time. `flwr run` takes about 20 s, and the guard against two runs on one
# folder reads active_run.json, which is written only after it returns; two resumes arriving in
# that window (a person and the watchdog, say) would otherwise both pass and both start.
_start_lock = threading.Lock()


@app.post("/runs", status_code=202, dependencies=[Depends(require_operator)])
def start_run(req: RunRequest, request: Request) -> dict:
    if not _start_lock.acquire(blocking=False):
        request.state.audit = {"run": req.name, "request": req.model_dump()}
        raise HTTPException(409, "another run request is being processed; try again in a few seconds")
    try:
        return _start_run(req, request)
    finally:
        _start_lock.release()


def _start_run(req: RunRequest, request: Request) -> dict:
    # What was asked, for the audit log (allow-listed settings only; there are no secrets here).
    request.state.audit = {"run": req.name, "request": req.model_dump()}
    if not RUN_NAME.match(req.name):
        raise HTTPException(422, "name must be 1-40 lower-case letters, digits or hyphens")
    if req.task not in TASKS or req.task not in TASK_DATA:
        raise HTTPException(422, f"unknown task {req.task!r}; known: {', '.join(sorted(TASK_DATA))}")
    if req.task == "model-spec":
        if not req.spec_hash or not req.dataset:
            raise HTTPException(422, "task model-spec needs spec_hash (an approved description) and dataset")
        stored = _load_spec(req.spec_hash)
        if stored is None:
            raise HTTPException(404, "no stored description with that hash (POST /specs first)")
        if stored["status"] != "approved":
            raise HTTPException(409, f"description {stored['spec']['name']} is {stored['status']}, not approved")
        if (req.dp or req.secagg) and not (HOME / "fedfleet-data" / f"{req.dataset}-test.npz").is_file():
            raise HTTPException(422, "DP and SecAgg+ turn site evaluation off, so a model-spec run with "
                                     f"them needs a test set on the aggregator: ~/fedfleet-data/{req.dataset}-test.npz")
    elif req.spec_hash or req.dataset:
        raise HTTPException(422, "spec_hash and dataset are only for task model-spec")
    if req.chaos_secagg_drop and not req.secagg:
        raise HTTPException(422, "chaos_secagg_drop is a SecAgg+ drill; it needs secagg=true")
    if req.secagg and req.compression != "none":
        raise HTTPException(422, "secagg cannot be combined with compression: SecAgg+ quantises "
                                 "updates itself, and masked values do not compress")
    if req.dp and req.compression != "none":
        raise HTTPException(422, "dp cannot be combined with compression: compression and error "
                                 "feedback change the update after clipping, so the clipping bound "
                                 "and epsilon would not hold")
    if req.dp and req.dp_mode == "local" and req.secagg:
        raise HTTPException(422, "dp_mode local is not available with secagg: FedFleet's SecAgg+ path "
                                 "adds central noise after unmasking")
    if req.dp_max_epsilon > 0 and not (req.dp and req.dp_noise_multiplier > 0):
        raise HTTPException(422, "dp_max_epsilon needs dp=true and dp_noise_multiplier above 0: "
                                 "without noise epsilon is unbounded")
    metrics_dir = HOME / f"fedfleet-runs-{req.name}"
    done = None
    if req.resume:
        if not (metrics_dir / "latest_checkpoint.pt").is_file():
            raise HTTPException(409, f"resume needs fedfleet-runs-{req.name}/latest_checkpoint.pt on the aggregator")
        done, last_dp, last_secagg, last_task, last_spec = _done_rounds(metrics_dir / "rounds.jsonl")
        if last_task != req.task:
            raise HTTPException(409, f"resume with the run's own task ({last_task}): a checkpoint "
                                     "holds one model and cannot continue as another")
        if (last_spec or "") != req.spec_hash:
            raise HTTPException(409, "resume with the run's own model description "
                                     f"({(last_spec or 'none')[:12]})")
        if last_secagg != req.secagg:
            raise HTTPException(409, "resume with the same aggregation as the original run: "
                                     + ("it ran with secagg" if last_secagg else "it ran without secagg"))
        # Epsilon covers every released model only if a DP run resumes with the same privacy
        # settings (the aggregator checks the saved ledger too; this refuses early and says why).
        was_noisy = bool(last_dp) and (last_dp.get("noise_multiplier") or 0) > 0
        now_noisy = req.dp and req.dp_noise_multiplier > 0
        if was_noisy != now_noisy:
            raise HTTPException(409, "resume with the same privacy settings as the original run: "
                                     + ("it ran with DP noise" if was_noisy else "it ran without DP noise"))
        if was_noisy and (last_dp.get("mode") or "central") != req.dp_mode:
            raise HTTPException(409, "resume a DP run with its original dp_mode "
                                     f"({last_dp.get('mode') or 'central'})")
        if was_noisy and (abs(float(last_dp.get("noise_multiplier", 0)) - req.dp_noise_multiplier) > 1e-12
                          or abs(float(last_dp.get("delta", 0)) - req.dp_delta) > 1e-15):
            raise HTTPException(409, "resume a DP run with its original noise multiplier and delta "
                                     f"({last_dp.get('noise_multiplier')}, {last_dp.get('delta')})")
        # As in Flower, max_epsilon belongs to the run (its saved ledger keeps it): a resume must
        # use the run's own value, and one that has spent it cannot continue.
        saved_max = float((last_dp or {}).get("max_epsilon") or 0.0)
        if was_noisy and saved_max != req.dp_max_epsilon:
            raise HTTPException(409, "resume a DP run with its original dp_max_epsilon "
                                     f"({saved_max:g}; 0 = none)")
        if req.dp_max_epsilon > 0 and was_noisy:
            exceeds, spent = _next_release_exceeds(last_dp, req.dp_max_epsilon)
            if exceeds:
                raise HTTPException(409, f"privacy budget already spent: epsilon is {spent:.4g}, and one "
                                         f"more round would pass max_epsilon {req.dp_max_epsilon:g}")
        marker = metrics_dir / "active_run.json"
        if marker.is_file():
            try:
                prev = json.loads(marker.read_text()).get("run_id")
                busy = bool(prev) and _run_active(prev)
            except Exception:
                raise HTTPException(503, "could not check whether this run is still in progress (flwr ls)")
            if busy:
                raise HTTPException(409, f"run {prev} is still in progress in fedfleet-runs-{req.name}; "
                                         "wait for it to finish or stop it first")
        if done >= req.rounds:
            raise HTTPException(409, f"fedfleet-runs-{req.name} already has {done} rounds; ask for more than that")
    elif metrics_dir.exists():
        raise HTTPException(409, f"run folder fedfleet-runs-{req.name} already exists; pick a new name")
    # One run at a time: two runs on the same sites compete for their CPU, which slows both
    # and makes every timing (and so every cost) wrong.
    try:
        busy = _other_active_run(metrics_dir)
    except Exception:
        raise HTTPException(503, "could not check for a run in progress (flwr ls)")
    try:
        online = _online_sites(fresh=True)
    except Exception:
        raise HTTPException(503, "could not read the list of sites from the aggregator (flwr supernode ls)")
    if busy and not (req.queue_if_busy or req.wait_for_sites):
        raise HTTPException(409, f"run {busy} is in progress; FedFleet runs one at a time "
                                 "(ask with queue_if_busy to start this one after it)")
    if busy or (online < req.min_nodes and req.wait_for_sites):
        # Hand the run to the elasticity controller (deploy/elastic): it starts the Azure site if
        # its cost guard allows, and submits this request (without wait_for_sites) once enough
        # sites are online and no run is in progress, or gives up after its queue timeout.
        q = ELASTIC_DIR / "queue"
        q.mkdir(parents=True, exist_ok=True)
        entry = q / f"{req.name}.json"
        if entry.exists():
            raise HTTPException(409, f"a run named {req.name} is already queued")
        body = {**req.model_dump(), "wait_for_sites": False, "queue_if_busy": False}
        entry.write_text(json.dumps({"queued_at": round(time.time(), 3), "online": online,
                                     "request": body}) + "\n")
        request.state.audit["queued"] = True
        return {"queued": True, "run": f"fedfleet-runs-{req.name}", "online": online,
                "needed": req.min_nodes, "behind": busy, "watch": "/overview"}
    if online < req.min_nodes:
        raise HTTPException(409, f"only {online} site(s) online, and this run needs {req.min_nodes}; "
                                 "start the sites first, or ask with wait_for_sites")
    cmd = [str(DIR / ".venv" / "bin" / "flwr"), "run", str(DIR), CONNECTION,
           "--run-config", _run_config(req, f"~/fedfleet-runs-{req.name}")]
    env = {**os.environ, "FLWR_DISABLE_RUNTIME_DEPENDENCY_INSTALLATION": "1",
           "PATH": f"{DIR / '.venv' / 'bin'}:{os.environ.get('PATH', '/usr/bin:/bin')}"}
    try:
        r = subprocess.run(cmd, cwd=DIR, env=env, capture_output=True, text=True, timeout=120)
    except subprocess.TimeoutExpired:
        raise HTTPException(504, "flwr run did not return within 120 s")
    text = r.stdout + r.stderr
    m = re.search(r"Successfully started run (\d+)", text)
    if r.returncode != 0 or not m:
        tail = "\n".join(text.strip().splitlines()[-5:])
        raise HTTPException(502, f"flwr run failed (exit {r.returncode}): {tail}")
    _flwr_invalidate()
    # Remember which run uses this folder, so a resume cannot start while it is still going.
    metrics_dir.mkdir(parents=True, exist_ok=True)
    # The request is kept too, so the watchdog can resume exactly this run after a crash.
    (metrics_dir / "active_run.json").write_text(json.dumps({
        "run_id": m.group(1), "resume": req.resume, "started": round(time.time(), 3),
        "request": req.model_dump()}) + "\n")
    request.state.audit["run_id"] = m.group(1)
    return {"run_id": m.group(1), "run": f"fedfleet-runs-{req.name}", "task": req.task,
            "spec_hash": req.spec_hash or None, "dataset": req.dataset or None, "rounds": req.rounds,
            "min_nodes": req.min_nodes, "compression": req.compression, "dp": req.dp, "dp_mode": req.dp_mode if req.dp else None,
            "dp_max_epsilon": req.dp_max_epsilon or None, "resume": req.resume, "secagg": req.secagg, "rounds_done_before": done, "watch": f"/runs/fedfleet-runs-{req.name}"}


# ---------------------------------------------------------------- v2: console endpoints

def _flwr_runs(fresh: bool = False) -> dict[str, dict]:
    """Every run Flower knows: run id -> {status, details, elapsed}."""
    out = {}
    for r in _flwr_cached("ls", fresh=fresh).get("runs", []):
        out[str(r.get("run-id"))] = {"status": r.get("status"), "details": r.get("status-details"),
                                     "elapsed": r.get("elapsed")}
    return out


def _flwr_nodes() -> list[dict]:
    return _flwr_cached("supernode", "ls").get("nodes", [])


def _queued() -> dict[str, dict]:
    out = {}
    for f in sorted((ELASTIC_DIR / "queue").glob("*.json")):
        try:
            out[f"fedfleet-runs-{f.stem}"] = json.loads(f.read_text())
        except (OSError, json.JSONDecodeError):
            continue
    return out


def _elastic_state() -> dict | None:
    try:
        return json.loads((ELASTIC_DIR / "state.json").read_text())
    except (OSError, json.JSONDecodeError):
        return None


def _last_settings(path: Path) -> dict:
    """Task and settings of a run's latest round, for the console's run list."""
    last = {}
    for row in _rows(path)[0]:
        if isinstance(row.get("round"), int) and row["round"] >= 1:
            last = row
    dp = last.get("dp") or None
    return {"task": last.get("task") or DEFAULT_TASK, "mode": last.get("mode"),
            "compression": last.get("compression"), "secagg": "secagg" in last,
            "dp_mode": (dp or {}).get("mode") or ("central" if dp else None),
            "epsilon": (dp or {}).get("epsilon")}


def _run_state(folder: Path, flwr_runs: dict | None) -> dict:
    """Live state of one run folder: queued, or the state Flower gives its latest run id."""
    marker = folder / "active_run.json"
    if not marker.is_file():
        return {"state": "finished", "run_id": None, "stoppable": False}
    try:
        info = json.loads(marker.read_text())
    except (OSError, json.JSONDecodeError):
        return {"state": "unknown", "run_id": None, "stoppable": False}
    rid = str(info.get("run_id") or "")
    if flwr_runs is None:
        return {"state": "unknown", "run_id": rid, "stoppable": False}
    st = flwr_runs.get(rid) or {}
    # Flower answered but has no such run: it ran on another aggregator and its folder was copied
    # here (the 13.4 migration drill), so it is over; this aggregator cannot stop or resume it.
    status = st.get("status") or ("finished:elsewhere" if rid else "unknown")
    active = status.split(":")[0] in ACTIVE
    req = info.get("request") or {}
    return {"state": status, "run_id": rid, "details": st.get("details") or None,
            "stoppable": active, "target_rounds": req.get("rounds"),
            "requested_task": req.get("task") or DEFAULT_TASK, "started": info.get("started")}


def _all_runs(flwr_runs: dict | None) -> list[dict]:
    out = []
    for name, path in _run_files().items():
        item = {**_summary(name, path), **_last_settings(path)}
        item.update(_run_state(path.parent, flwr_runs) if path.parent.parent == HOME else
                    {"state": "finished", "run_id": None, "stoppable": False})
        if not item.get("rounds") and item.get("requested_task"):
            item["task"] = item["requested_task"]       # no round logged yet: the task asked for
        item.pop("requested_task", None)
        out.append(item)
    for name, e in _queued().items():
        req = e.get("request") or {}
        out.append({"run": name, "state": "queued", "stoppable": True, "rounds": 0,
                    "task": req.get("task") or DEFAULT_TASK, "target_rounds": req.get("rounds"),
                    "queued_at": e.get("queued_at"), "needed": req.get("min_nodes"),
                    "last_timestamp": e.get("queued_at")})
    out.sort(key=lambda r: r.get("last_timestamp") or 0, reverse=True)
    return out


def _site_label(s: dict) -> str:
    """The same names the exporter gives sites: site-<partition>, or node-<id> for a site that joined."""
    if s.get("site") is not None:
        return f"site-{s['site']}"
    return f"node-{s['node']}" if s.get("node") is not None else "unknown"


@app.get("/metrics/{name:path}", dependencies=[Depends(require_key)])
def run_metrics(name: str) -> dict:
    """Every round of one run with the values the Grafana panels plot, for the console's Metrics page.
    Read from the run's rounds.jsonl, the file the exporter turns into Prometheus metrics, so the two agree."""
    return _shared(f"metrics:{name}", lambda: _run_metrics(name))


def _run_metrics(name: str) -> dict:
    path = _run_files().get(name)
    if path is None:
        raise HTTPException(404, "no such run")
    rows, bad = _rows(path)
    rates = _rates()
    computed = {id(r): c for r, c in run_costs(rows, rates)} if rates else {}
    out, total, resumed = [], 0.0, False
    for r in rows:
        if r.get("event") == "resumed":
            resumed = True
            continue
        if not (isinstance(r.get("round"), int) and r["round"] >= 1):
            continue
        c = r["cost"] if isinstance(r.get("cost"), dict) else computed.get(id(r)) or {}
        if c.get("total_usd") is not None:
            total += float(c["total_usd"])
        dp = r.get("dp") or {}
        sites = r.get("sites") or []
        clipped = [s.get("clipped") for s in sites if s.get("clipped") is not None]
        out.append({
            "round": r["round"], "timestamp": r.get("timestamp"),
            "accuracy": r.get("global_acc"), "loss": r.get("global_loss"),
            "online": r.get("nodes_online"), "asked": r.get("nodes_asked"), "replied": r.get("nodes_replied"),
            "dropped": r.get("nodes_dropped"), "bytes_up": r.get("bytes_up"), "bytes_down": r.get("bytes_down"),
            "seconds": r.get("train_round_seconds"), "wall_seconds": c.get("wall_seconds"),
            "provider_usd": c.get("provider_usd"), "customer_usd": c.get("customer_usd"),
            "total_usd": c.get("total_usd"), "cumulative_usd": round(total, 8) if c else None,
            "epsilon": dp.get("epsilon"), "max_epsilon": dp.get("max_epsilon"),
            "noise_multiplier": dp.get("noise_multiplier"), "dp_mode": dp.get("mode") if dp else None,
            "sites_clipped": sum(1 for x in clipped if x) if clipped else None,
            "sites": {_site_label(s): {"train_seconds": s.get("train_seconds"),
                                       "turnaround_seconds": s.get("turnaround_seconds")} for s in sites},
            "resumed": resumed,
        })
        resumed = False
    return {"run": name, "bad_lines": bad, "rounds": out,
            "note": "Costs are list prices before free tiers and credits."}


PROMETHEUS = os.environ.get("FEDFLEET_PROMETHEUS", "http://100.69.230.89:9090").rstrip("/")


def _prometheus_rules() -> dict:
    import urllib.request
    # Short: the console asks every few seconds, and a stopped Prometheus must not hold each poll.
    with urllib.request.urlopen(f"{PROMETHEUS}/api/v1/rules?type=alert", timeout=2) as r:
        return json.loads(r.read())


def _plain(template: str | None) -> str:
    """A rule's annotation without its templates: {{ $labels.service }} only has a value on a firing
    instance, so the rule-level text names the label instead ("service is not running ...") and drops
    values such as {{ $value }}."""
    text = re.sub(r"\{\{\s*\$labels\.(\w+)\s*\}\}", r"\1", template or "")
    return re.sub(r"\s*\{\{[^}]*\}\}\s*", " ", text).strip()     # {{ $value ... }}: no value without an instance


@app.get("/alerts", dependencies=[Depends(require_key)])
def alerts() -> dict:
    """The alert rules and their state as Prometheus evaluates them (the same rules that message Telegram)."""
    return _shared("alerts", _alerts)


def _alerts() -> dict:
    try:
        groups = _prometheus_rules()["data"]["groups"]
    except Exception:
        raise HTTPException(503, "could not read the alert rules from Prometheus")
    out = []
    for g in groups:
        for rule in g.get("rules", []):
            if rule.get("type") != "alerting":
                continue
            ann = rule.get("annotations") or {}
            instances = [{"summary": (a.get("annotations") or {}).get("summary"),
                          "since": a.get("activeAt"), "state": a.get("state")} for a in rule.get("alerts", [])]
            out.append({"name": rule["name"], "state": rule.get("state") or "inactive",
                        "severity": (rule.get("labels") or {}).get("severity"),
                        "summary": _plain(ann.get("summary")), "description": _plain(ann.get("description")),
                        "instances": instances})
    out.sort(key=lambda a: ({"firing": 0, "pending": 1}.get(a["state"], 2), a["name"]))
    return {"alerts": out, "firing": sum(1 for a in out if a["state"] == "firing")}


@app.get("/audit", dependencies=[Depends(require_operator)])
def audit_log() -> dict:
    """The latest 50 changes (every request but reads), newest first, for the console's Operations page.
    Successful reads are in reads.jsonl, so the end of audit.jsonl holds the changes."""
    try:
        with AUDIT.open("rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 512_000))
            lines = f.read().decode(errors="replace").splitlines()[1:]   # the first line may be cut
    except OSError:
        lines = []
    out = []
    for line in reversed(lines):
        try:
            e = json.loads(line)
        except json.JSONDecodeError:
            continue
        if e.get("method") in ("GET", "HEAD"):
            continue
        out.append({k: e.get(k) for k in ("time", "user", "token_id", "method", "path", "status", "run", "action")})
        if len(out) == 50:
            break
    return {"entries": out}


@app.get("/tasks", dependencies=[Depends(require_key)])
def tasks() -> dict:
    out = []
    for t in catalog():
        if t["name"] not in TASK_DATA:
            continue
        agg = AGGREGATOR_DATA[t["name"]]
        out.append({**t, "aggregator_has_data": None if agg is None else (HOME / agg).is_file(),
                    "site_data_path": TASK_DATA[t["name"]]["data-path"]})
    return {"tasks": out, "default": DEFAULT_TASK}


def _node_partitions() -> dict[str, int]:
    """Flower node id -> partition number of the built-in sites, from the newest run's latest round
    (each round row lists the sites that replied with both). Joined sites have no partition."""
    runs = sorted(_run_files().values(), key=lambda p: p.stat().st_mtime, reverse=True)
    for path in runs[:10]:
        rows, _ = _rows(path)
        for row in reversed(rows):
            found = {str(s["node"]): int(s["site"]) for s in row.get("sites") or []
                     if s.get("node") is not None and s.get("site") is not None}
            if found:
                return found
    return {}


@app.get("/sites", dependencies=[Depends(require_key)])
def sites() -> dict:
    try:
        nodes = _flwr_nodes()
    except Exception:
        raise HTTPException(503, "could not read the list of sites from the aggregator (flwr supernode ls)")
    keep = ("node-id", "status", "created-at", "online-at", "online-elapsed", "offline-at")
    names = {str(e.get("node_id")): e for e in _registry().values()}
    partitions = _node_partitions()
    machines = {k: v.get("name") for k, v in ((_rates() or {}).get("sites") or {}).items()}
    listed = []
    for n in nodes:
        row = {k.replace("-", "_"): n.get(k) for k in keep}
        joined = names.get(str(n.get("node-id")))
        part = None if joined else partitions.get(str(n.get("node-id")))
        row.update(name=joined["site"] if joined else (f"site-{part}" if part is not None else None),
                   joined=bool(joined), residency=joined.get("residency") if joined else None,
                   machine=machines.get(str(part)) if part is not None else None,
                   removed=bool(joined and joined.get("removed")))
        listed.append(row)
    st = _elastic_state() or {}
    rates = _rates() or {}
    azure = {k: st.get(k) for k in ("vm_power", "started_by_controller", "held_by_person", "vm_minutes_today",
                                    "budget_minutes_per_day", "vm_cost_today", "site_not_joined")} if st else None
    if azure is not None:
        azure["usd_per_hour"] = (rates.get("sites", {}).get("2") or {}).get("usd_per_hour")
    return {"sites": listed, "online": sum(1 for n in listed if n["status"] == "online"),
            "azure_site": azure,
            "azure_events": _recent_events(5)}


def _recent_events(n: int) -> list[dict]:
    """The controller's last n events (scale out/in, console requests and refusals)."""
    try:
        lines = (ELASTIC_DIR / "events.jsonl").read_text(errors="replace").splitlines()[-n:]
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


@app.get("/overview", dependencies=[Depends(require_key)])
def overview() -> dict:
    return _shared("overview", _overview)


def _overview() -> dict:
    try:
        flwr_runs = _flwr_runs()
    except Exception:
        flwr_runs = None
    try:
        site_info = sites()
    except HTTPException:
        site_info = {"sites": None, "online": None, "azure_site": None}
    return {"time": round(time.time(), 3), "status": status(), "sites": site_info,
            "runs": _all_runs(flwr_runs), "aggregator_reachable": flwr_runs is not None,
            "note": "Costs are list prices before free tiers and credits."}


@app.post("/runs/{name}/stop", status_code=202, dependencies=[Depends(require_operator)])
def stop_run(name: str, request: Request) -> dict:
    request.state.audit = {"run": name, "action": "stop"}
    if not RUN_NAME.match(name):
        raise HTTPException(422, "name must be 1-40 lower-case letters, digits or hyphens")
    q = ELASTIC_DIR / "queue" / f"{name}.json"
    if q.is_file():
        q.unlink()
        return {"run": f"fedfleet-runs-{name}", "stopped": "dequeued"}
    marker = HOME / f"fedfleet-runs-{name}" / "active_run.json"
    if not marker.is_file():
        raise HTTPException(404, f"no run named {name} was started through this API")
    try:
        rid = str(json.loads(marker.read_text()).get("run_id") or "")
    except (OSError, json.JSONDecodeError):
        raise HTTPException(500, "the run's active_run.json is unreadable")
    try:
        if not (rid and _run_active(rid)):
            raise HTTPException(409, f"run {rid or '?'} is not in progress")
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(503, "could not check the run's state (flwr ls)")
    cmd = [str(DIR / ".venv" / "bin" / "flwr"), "stop", rid, CONNECTION]
    try:
        r = subprocess.run(cmd, cwd=HOME, capture_output=True, text=True, timeout=30)
    except subprocess.TimeoutExpired:
        raise HTTPException(504, "flwr stop did not return within 30 s")
    if r.returncode != 0:
        tail = "\n".join((r.stdout + r.stderr).strip().splitlines()[-3:])
        raise HTTPException(502, f"flwr stop failed (exit {r.returncode}): {tail}")
    _flwr_invalidate()
    request.state.audit["run_id"] = rid
    return {"run": f"fedfleet-runs-{name}", "run_id": rid, "stopped": True,
            "note": "the checkpoint of the last finished round stays; resume continues from it"}


@app.get("/estimate", dependencies=[Depends(require_key)])
def estimate(task: str = DEFAULT_TASK, rounds: int = 5, min_nodes: int = 3, head_only: bool = True,
             compression: str = "none", secagg: bool = False, spec_hash: str = "") -> dict:
    """Seconds, bytes and cost per round from earlier completed rounds with the same task, mode,
    compression, aggregation and number of replying sites, times the rounds asked for."""
    if task not in TASK_DATA:
        raise HTTPException(422, f"unknown task {task!r}")
    if not 1 <= rounds <= 20 or not 1 <= min_nodes <= 3:
        raise HTTPException(422, "rounds must be 1-20 and min_nodes 1-3")
    mode = "head-only" if (head_only and _tasks()[task]["supports_head_only"]) else "full-model"
    rates = _rates()
    secs, up, cost, runs_used = [], [], [], set()
    for name, path in _run_files().items():
        rows, _ = _rows(path)
        costed = {id(r): c for r, c in run_costs(rows, rates)} if rates else {}
        for r in rows:
            if not (isinstance(r.get("round"), int) and r["round"] >= 1 and r.get("aggregated", True)):
                continue
            if ((r.get("task") or DEFAULT_TASK) != task or r.get("mode") != mode
                    or (r.get("spec") or "") != (spec_hash if task == "model-spec" else "")
                    or (r.get("compression") or "none") != compression or ("secagg" in r) != secagg
                    or r.get("nodes_replied") != min_nodes or r.get("dp")):
                continue
            c = r["cost"] if isinstance(r.get("cost"), dict) else costed.get(id(r))
            if not c or not c.get("wall_seconds"):
                continue
            secs.append(float(c["wall_seconds"]))
            up.append(int(r.get("bytes_up", 0)))
            cost.append((float(c.get("provider_usd", 0)), float(c.get("customer_usd", 0)),
                         float(c.get("total_usd", 0))))
            runs_used.add(name)
    if not secs:
        return {"basis": "none", "task": task, "mode": mode, "rounds": rounds,
                "message": "no earlier round of this kind; run one to get an estimate"}

    def med(xs):
        xs = sorted(xs)
        return xs[len(xs) // 2] if len(xs) % 2 else (xs[len(xs) // 2 - 1] + xs[len(xs) // 2]) / 2
    per = {"seconds": med(secs), "bytes_up": med(up), "provider_usd": med([c[0] for c in cost]),
           "customer_usd": med([c[1] for c in cost]), "total_usd": med([c[2] for c in cost])}
    return {"basis": "median of earlier rounds", "samples": len(secs), "from_runs": sorted(runs_used),
            "task": task, "mode": mode, "rounds": rounds, "per_round": per,
            "total": {k: v * rounds for k, v in per.items()},
            "note": "Excludes DP runs and start-up time; list prices before free tiers and credits."}


class SiteOperation(BaseModel):
    action: Literal["start", "stop"]
    confirm: str = Field(description='must be "site2": a typed confirmation, as in the console')


@app.post("/operations/site2", status_code=202, dependencies=[Depends(require_operator)])
def site2_operation(op: SiteOperation, request: Request) -> dict:
    """Leave a request for the elasticity controller, which owns the only Azure credential.

    start: the controller starts the VM if today's minutes are under its budget, then treats it
    as its own, so it is deallocated again after its idle time once no run needs it.
    stop:  the controller deallocates the VM, but never while a run is in progress and never a
    VM a person is holding (scripts/cloud_up.sh)."""
    request.state.audit = {"action": f"site2-{op.action}"}
    if op.confirm != "site2":
        raise HTTPException(422, 'type "site2" in confirm to power the Azure site on or off')
    st = _elastic_state()
    if st is None:
        raise HTTPException(503, "the elasticity controller has not written its state; is it running?")
    if op.action == "start" and st.get("vm_power") in ("running", "starting"):
        raise HTTPException(409, f"the Azure site is already {st.get('vm_power')}")
    if op.action == "stop" and st.get("vm_power") in ("deallocated", "deallocating", "stopped"):
        raise HTTPException(409, f"the Azure site is already {st.get('vm_power')}")
    if op.action == "start":
        spent = float(st.get("vm_minutes_today") or 0)
        budget = float(st.get("budget_minutes_per_day") or 0)
        if spent >= budget:
            raise HTTPException(409, f"today's Azure budget is used: {spent:.0f} of {budget:.0f} VM minutes")
    if op.action == "stop" and st.get("held_by_person"):
        raise HTTPException(409, "a person is holding the Azure site (scripts/cloud_up.sh); "
                                 "release it with scripts/cloud_down.sh")
    ELASTIC_DIR.mkdir(parents=True, exist_ok=True)
    f = ELASTIC_DIR / "command.json"
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps({"action": op.action, "at": round(time.time(), 3)}) + "\n")
    tmp.replace(f)
    return {"requested": op.action, "watch": "/sites (azure_site.vm_power)",
            "note": "the controller acts on its next check, within a minute"}


# ---------------------------------------------------------------- model descriptions

class SpecSubmission(BaseModel):
    spec: dict = Field(description="a model description (fedfleet/spec.py)")


def _spec_public(stored: dict, full: bool = False) -> dict:
    keys = ("hash", "status", "params", "update_bytes", "submitted_at", "decided_at", "submitted_by",
            "decided_by")
    out = {k: stored.get(k) for k in keys}
    out.update(name=stored["spec"]["name"], input=stored["spec"]["input"], classes=stored["spec"]["classes"])
    if full:
        out.update(spec=stored["spec"], json=stored["json"], layers=stored["layers"])
    return out


@app.post("/specs", status_code=201, dependencies=[Depends(require_key)])
def submit_spec(sub: SpecSubmission, request: Request) -> dict:
    try:
        info = check_spec(sub.spec)
    except SpecError as e:
        raise HTTPException(422, f"model description refused: {e}")
    request.state.audit = {"action": "spec-submit", "spec": info["hash"], "name": info["spec"]["name"]}
    existing = _load_spec(info["hash"])
    if existing is not None:
        return {**_spec_public(existing, full=True), "existing": True}
    stored = {**info, "status": "submitted", "submitted_at": round(time.time(), 3),
              "submitted_by": _caller(request), "decided_at": None}
    SPECS_DIR.mkdir(parents=True, exist_ok=True)
    tmp = SPECS_DIR / f"{info['hash']}.tmp"
    tmp.write_text(json.dumps(stored) + "\n")
    tmp.replace(SPECS_DIR / f"{info['hash']}.json")
    return _spec_public(stored, full=True)


@app.get("/specs", dependencies=[Depends(require_key)])
def list_specs() -> dict:
    out = []
    for f in SPECS_DIR.glob("*.json"):
        stored = _load_spec(f.stem)
        if stored:
            out.append(_spec_public(stored))
    out.sort(key=lambda s: s.get("submitted_at") or 0, reverse=True)
    return {"specs": out}


@app.get("/specs/{h}", dependencies=[Depends(require_key)])
def get_spec(h: str) -> dict:
    stored = _load_spec(h)
    if stored is None:
        raise HTTPException(404, "no such description")
    return _spec_public(stored, full=True)


@app.post("/specs/{h}/{decision}", dependencies=[Depends(require_operator)])
def decide_spec(h: str, decision: Literal["approve", "reject"], request: Request) -> dict:
    request.state.audit = {"action": f"spec-{decision}", "spec": h}
    stored = _load_spec(h)
    if stored is None:
        raise HTTPException(404, "no such description")
    stored["status"] = "approved" if decision == "approve" else "rejected"
    stored["decided_at"] = round(time.time(), 3)
    stored["decided_by"] = _caller(request)
    tmp = SPECS_DIR / f"{h}.tmp"
    tmp.write_text(json.dumps(stored) + "\n")
    tmp.replace(SPECS_DIR / f"{h}.json")
    return _spec_public(stored)


# ---------------------------------------------------------------- sites joining (C2)

SITE_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{1,30}$")


def _registry() -> dict[str, dict]:
    try:
        return json.loads((SITES_DIR / "registry.json").read_text())
    except (OSError, json.JSONDecodeError):
        return {}


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1) + "\n")
    tmp.replace(path)


def _join(jid: str) -> dict | None:
    if not re.match(r"^[0-9a-f]{16}$", jid or ""):
        return None
    try:
        return json.loads((SITES_DIR / "joins" / f"{jid}.json").read_text())
    except (OSError, json.JSONDecodeError):
        return None


def _check_site_key(text: str) -> str:
    """A site's public key, as flwr supernode register takes it: OpenSSH, NIST P-384.
    Returns its SHA-256 fingerprint."""
    import base64
    import hashlib
    from cryptography.hazmat.primitives import serialization as ser
    from cryptography.hazmat.primitives.asymmetric import ec
    line = text.strip()
    if len(line) > 1000 or "\n" in line:
        raise HTTPException(422, "public_key: one line, as printed by site_cli init")
    try:
        key = ser.load_ssh_public_key(" ".join(line.split()[:2]).encode())
    except (ValueError, TypeError):
        raise HTTPException(422, "public_key is not an OpenSSH public key")
    if not isinstance(key, ec.EllipticCurvePublicKey) or key.curve.name != "secp384r1":
        raise HTTPException(422, "public_key must be an ECDSA P-384 key (made by site_cli init)")
    blob = base64.b64decode(line.split()[1])
    return "SHA256:" + base64.b64encode(hashlib.sha256(blob).digest()).decode().rstrip("=")


class JoinRequest(BaseModel):
    site: str = Field(description="the site's name: 2-31 lower-case letters, digits or hyphens")
    public_key: str = Field(description="the site's public key, as printed by python -m fedfleet.site_cli init")
    residency: Literal["apac", "eu"] = Field(description="where the site's data must stay: it may only "
                                                         "reach aggregators in that region")
    contact: str = Field("", max_length=80, description="who runs the site (shown to the operator)")


@app.post("/joins", status_code=201, dependencies=[Depends(require_key)])
def request_join(req: JoinRequest, request: Request) -> dict:
    request.state.audit = {"action": "join-request", "site": req.site}
    if not SITE_NAME.match(req.site):
        raise HTTPException(422, "site: 2-31 lower-case letters, digits or hyphens")
    fingerprint = _check_site_key(req.public_key)
    live = {e["site"] for e in _registry().values() if not e.get("removed")}
    pending = [j for j in (_join(f.stem) for f in (SITES_DIR / "joins").glob("*.json")) if j]
    if req.site in live or any(j["site"] == req.site and j["status"] == "pending" for j in pending):
        raise HTTPException(409, f"a site named {req.site} has already joined or asked to")
    if any(j["fingerprint"] == fingerprint and j["status"] in ("pending", "approved") for j in pending):
        raise HTTPException(409, "this public key is already in use; each site makes its own")
    jid = os.urandom(8).hex()
    entry = {"id": jid, "site": req.site, "public_key": " ".join(req.public_key.split()[:2]),
             "fingerprint": fingerprint, "residency": req.residency, "contact": req.contact,
             "status": "pending", "requested_at": round(time.time(), 3),
             "requested_by": _caller(request)}
    _write_json(SITES_DIR / "joins" / f"{jid}.json", entry)
    return {k: entry[k] for k in ("id", "site", "fingerprint", "residency", "status")}


@app.get("/joins", dependencies=[Depends(require_key)])
def list_joins() -> dict:
    out = [j for j in (_join(f.stem) for f in (SITES_DIR / "joins").glob("*.json")) if j]
    out.sort(key=lambda j: j.get("requested_at") or 0, reverse=True)
    keep = ("id", "site", "fingerprint", "residency", "contact", "status", "requested_at",
            "requested_by", "decided_at", "decided_by", "node_id", "tailscale")
    return {"joins": [{k: j.get(k) for k in keep} for j in out]}


def _register_site_key(site: str, public_key: str) -> str:
    """flwr supernode register: the aggregator will accept connections signed with this key."""
    import tempfile
    with tempfile.NamedTemporaryFile("w", suffix=".pub", delete=False) as f:
        f.write(f"{public_key} {site}\n")
        pub = f.name
    try:
        cmd = [str(DIR / ".venv" / "bin" / "flwr"), "supernode", "register", pub, CONNECTION,
               "--name", site, "--format", "json"]
        r = subprocess.run(cmd, cwd=HOME, capture_output=True, text=True, timeout=30)
    finally:
        os.unlink(pub)
    try:
        node_id = str(json.loads(r.stdout).get("node-id") or "")
    except json.JSONDecodeError:
        node_id = ""
    if r.returncode != 0 or not node_id:
        tail = "\n".join((r.stdout + r.stderr).strip().splitlines()[-3:])
        raise HTTPException(502, f"flwr supernode register failed: {tail}")
    return node_id


def _mint_tailscale_key(site: str, residency: str) -> dict | None:
    import tailscale_keys
    cred = tailscale_keys.credential()
    if cred is None:
        return None
    try:
        return tailscale_keys.mint_site_key(cred, site, residency)
    except tailscale_keys.TailscaleError as e:
        raise HTTPException(502, f"could not make the site's Tailscale key: {e}")


def _deployed_commit() -> str | None:
    try:
        c = (DIR / "DEPLOYED_COMMIT").read_text().strip()
        return c if re.match(r"^[0-9a-f]{40}$", c) else None
    except OSError:
        return None


@app.post("/joins/{jid}/{decision}", dependencies=[Depends(require_operator)])
def decide_join(jid: str, decision: Literal["approve", "reject"], request: Request) -> dict:
    request.state.audit = {"action": f"join-{decision}", "join": jid}
    j = _join(jid)
    if j is None:
        raise HTTPException(404, "no such join request")
    if j["status"] != "pending":
        raise HTTPException(409, f"this request is already {j['status']}")
    request.state.audit["site"] = j["site"]
    if decision == "reject":
        j.update(status="rejected", decided_at=round(time.time(), 3), decided_by=_caller(request))
        _write_json(SITES_DIR / "joins" / f"{jid}.json", j)
        return {"id": jid, "site": j["site"], "status": "rejected"}
    try:
        ca = (DIR / "certificates" / "ca.pem").read_text()
    except OSError:
        raise HTTPException(503, "the aggregator's CA certificate (certificates/ca.pem) is missing")
    # Mint the Tailscale key first: if that fails, nothing has been registered yet.
    ts = _mint_tailscale_key(j["site"], j["residency"])
    node_id = _register_site_key(j["site"], j["public_key"])
    _flwr_invalidate()
    now = round(time.time(), 3)
    j.update(status="approved", decided_at=now, decided_by=_caller(request), node_id=node_id, tailscale=bool(ts))
    _write_json(SITES_DIR / "joins" / f"{jid}.json", j)
    reg = _registry()
    reg[j["site"]] = {"site": j["site"], "node_id": node_id, "fingerprint": j["fingerprint"],
                      "residency": j["residency"], "joined_at": now, "join": jid}
    _write_json(SITES_DIR / "registry.json", reg)
    commit = _deployed_commit()
    kit = {
        "format": "fedfleet-startup-kit/1", "site": j["site"], "node_id": node_id,
        "superlink": SITE_SUPERLINK, "ca_pem": ca, "fingerprint": j["fingerprint"],
        "residency": j["residency"], "issued_at": now,
        "tailscale": None if ts is None else {"auth_key": ts["auth_key"], "tags": ts["tags"],
                                              "hostname": f"fedfleet-{j['site']}",
                                              "valid_until": now + ts["expires_s"]},
        "fedfleet": {"repo": "https://github.com/RA-1020/fedfleet", "commit": commit,
                     "install": ("pip install 'git+https://github.com/RA-1020/fedfleet@" + commit + "'")
                     if commit else None},
    }
    note = ("Download this kit now: it is shown once and holds a one-time Tailscale key. On the site: "
            "python -m fedfleet.site_cli setup --kit kit.json")
    if ts is None:
        note += (". No Tailscale OAuth client is configured on the aggregator, so give this site "
                 "Tailscale access with tag:guest-site by hand")
    return {"id": jid, "site": j["site"], "status": "approved", "node_id": node_id, "kit": kit, "note": note}


@app.post("/sites/{name}/remove", dependencies=[Depends(require_operator)])
def remove_site(name: str, request: Request) -> dict:
    request.state.audit = {"action": "site-remove", "site": name}
    reg = _registry()
    entry = reg.get(name)
    if not SITE_NAME.match(name) or entry is None or entry.get("removed"):
        raise HTTPException(404, "no joined site with that name")
    cmd = [str(DIR / ".venv" / "bin" / "flwr"), "supernode", "unregister", str(entry["node_id"]), CONNECTION]
    r = subprocess.run(cmd, cwd=HOME, capture_output=True, text=True, timeout=30)
    if r.returncode != 0:
        tail = "\n".join((r.stdout + r.stderr).strip().splitlines()[-3:])
        raise HTTPException(502, f"flwr supernode unregister failed: {tail}")
    entry.update(removed=True, removed_at=round(time.time(), 3))
    _write_json(SITES_DIR / "registry.json", reg)
    _flwr_invalidate()
    return {"site": name, "removed": True,
            "note": "its key is unregistered; remove its device from the tailnet in the Tailscale admin console"}
