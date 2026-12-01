"""Results store with a manifest per experiment run (task 14.1).

    python scripts/results.py add KIND TAG FILE... [--param k=v ...] [--note TEXT] [--source TEXT]
    python scripts/results.py verify
    python scripts/results.py index

`add` copies an experiment's result files into results/KIND/TAG/ and writes manifest.json beside
them: when it was added, the git commit it was produced with (and whether the tree had
uncommitted changes), the parameters, a note on where the files came from, and each file's size
and SHA-256. `verify` checks every stored file against its manifest. `index` rewrites
results/INDEX.md, the table of everything in the store.

Before copying, each text file is checked: anything that looks like a credential (a SAS
signature, a bearer token, an account key, a private key) stops the copy, and so does a public
IPv4 address unless --allow-ip is given. Tailscale (100.64.0.0/10) and private addresses are
fine. The user's home folder is replaced with ~ so that paths do not carry the account name.
Large raw logs stay out of git; the store holds the small summaries the experiment scripts write.
"""

from __future__ import annotations

import argparse
import hashlib
import ipaddress
import json
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STORE = ROOT / "results"
KIND_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
SECRET_PATTERNS = [
    (re.compile(r"[?&]sig=[A-Za-z0-9%/+=]{10,}"), "SAS signature"),
    (re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/=-]{16,}"), "bearer token"),
    (re.compile(r"(?i)accountkey=[A-Za-z0-9+/=]{20,}"), "storage account key"),
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"), "private key"),
    (re.compile(r"tskey-[A-Za-z0-9-]{10,}"), "Tailscale key"),
    (re.compile(r"(?i)[?&]code=[A-Za-z0-9_-]{20,}"), "function key"),
]
IPV4_RE = re.compile(r"(?<![\d.])(\d{1,3}(?:\.\d{1,3}){3})(?![\d.])")
TAILNET = ipaddress.ip_network("100.64.0.0/10")
MAX_BYTES = 5_000_000


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def public_ips(text: str) -> list[str]:
    out = []
    for m in IPV4_RE.findall(text):
        try:
            ip = ipaddress.ip_address(m)
        except ValueError:
            continue
        if ip.is_global and ip not in TAILNET:
            out.append(m)
    return sorted(set(out))


def problems(text: str, allow_ip: bool = False) -> list[str]:
    found = [name for rx, name in SECRET_PATTERNS if rx.search(text)]
    if not allow_ip:
        found += [f"public IP address {ip}" for ip in public_ips(text)]
    return found


def clean(text: str, home: str | None = None) -> str:
    home = home if home is not None else str(Path.home())
    return text.replace(home, "~") if home and home != "/" else text


def git_state() -> dict:
    def g(*args):
        r = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)
        return r.stdout.strip() if r.returncode == 0 else None
    commit = g("rev-parse", "--short", "HEAD")
    dirty = g("status", "--porcelain", "--untracked-files=no")
    return {"commit": commit, "uncommitted_changes": bool(dirty) if dirty is not None else None}


def add(kind: str, tag: str, files: list[Path], params: dict, note: str, source: str,
        allow_ip: bool = False, store: Path = STORE) -> Path:
    if not KIND_RE.match(kind) or not KIND_RE.match(tag):
        raise SystemExit("KIND and TAG: lower-case letters, digits and hyphens, up to 32")
    dest = store / kind / tag
    if dest.exists():
        raise SystemExit(f"{dest.relative_to(store.parent)} exists; use another TAG")
    staged = []
    for f in files:
        f = f.expanduser()
        if not f.is_file():
            raise SystemExit(f"not a file: {f}")
        if f.stat().st_size > MAX_BYTES:
            raise SystemExit(f"{f.name} is over {MAX_BYTES // 1_000_000} MB; keep raw logs out of git")
        try:
            text = clean(f.read_text())
        except UnicodeDecodeError:
            raise SystemExit(f"{f.name} is not text; the store keeps text summaries only") from None
        bad = problems(text, allow_ip)
        if bad:
            raise SystemExit(f"{f.name}: not stored, it contains: {', '.join(bad)}")
        staged.append((f.name, text))
    dest.mkdir(parents=True)
    entries = []
    for name, text in staged:
        p = dest / name
        p.write_text(text)
        entries.append({"name": name, "bytes": p.stat().st_size, "sha256": sha256(p)})
    manifest = {"kind": kind, "tag": tag, "added_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "git": git_state(), "params": params, "source": source, "note": note, "files": entries}
    (dest / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return dest


def manifests(store: Path = STORE) -> list[tuple[Path, dict]]:
    return [(m.parent, json.loads(m.read_text())) for m in sorted(store.glob("*/*/manifest.json"))]


def verify(store: Path = STORE) -> list[str]:
    bad = []
    for d, m in manifests(store):
        names = {e["name"] for e in m["files"]}
        for e in m["files"]:
            p = d / e["name"]
            if not p.exists():
                bad.append(f"{d.relative_to(store)}/{e['name']}: missing")
            elif sha256(p) != e["sha256"]:
                bad.append(f"{d.relative_to(store)}/{e['name']}: changed since it was added")
        for p in d.iterdir():
            if p.name != "manifest.json" and p.name not in names:
                bad.append(f"{d.relative_to(store)}/{p.name}: not in the manifest")
    return bad


def index(store: Path = STORE) -> str:
    lines = ["# Results store", "",
             "Written by `python scripts/results.py index`; do not edit by hand. Each folder holds an",
             "experiment run's result files and a manifest.json with their SHA-256, the git commit and",
             "the parameters. `python scripts/results.py verify` checks them.", "",
             "| Kind | Tag | Added (UTC) | Commit | Files | Note |", "|---|---|---|---|---|---|"]
    for d, m in manifests(store):
        g = m.get("git") or {}
        commit = (g.get("commit") or "?") + (" (uncommitted changes)" if g.get("uncommitted_changes") else "")
        files = ", ".join(f"[{e['name']}]({m['kind']}/{m['tag']}/{e['name']})" for e in m["files"])
        note = (m.get("note") or "").replace("|", "/")
        lines.append(f"| {m['kind']} | {m['tag']} | {m['added_utc']} | {commit} | {files} | {note} |")
    text = "\n".join(lines) + "\n"
    (store / "INDEX.md").write_text(text)
    return text


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    a_add = sub.add_parser("add")
    a_add.add_argument("kind")
    a_add.add_argument("tag")
    a_add.add_argument("files", nargs="+", type=Path)
    a_add.add_argument("--param", action="append", default=[], help="k=v, repeatable")
    a_add.add_argument("--note", default="")
    a_add.add_argument("--source", default="", help="where the files came from (script and command)")
    a_add.add_argument("--allow-ip", action="store_true", help="store files with public IP addresses")
    sub.add_parser("verify")
    sub.add_parser("index")
    a = p.parse_args()
    if a.cmd == "add":
        params = {}
        for kv in a.param:
            k, sep, v = kv.partition("=")
            if not sep:
                raise SystemExit(f"--param {kv}: expected k=v")
            params[k] = v
        d = add(a.kind, a.tag, a.files, params, a.note, a.source, a.allow_ip)
        index()
        print(f"stored {len(a.files)} file(s) in {d.relative_to(ROOT)}; results/INDEX.md updated")
        return 0
    if a.cmd == "verify":
        bad = verify()
        for b in bad:
            print(b)
        print(f"{len(manifests())} manifests, {'all files match' if not bad else f'{len(bad)} problem(s)'}")
        return 1 if bad else 0
    index()
    print(f"results/INDEX.md: {len(manifests())} entries")
    return 0


if __name__ == "__main__":
    sys.exit(main())
