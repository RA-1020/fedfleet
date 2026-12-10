"""Download a task's public dataset and check it.

    python3 scripts/fetch_dataset.py cifar10 [--dest ~/fedfleet-data]

cifar10: the CIFAR-10 python archive (163 MB) from the University of Toronto, checked against
its published MD5. Point the run at it with data-path="~/fedfleet-data/cifar-10-python.tar.gz"
(the cifar10-cnn task reads the archive directly, no extraction needed). Every site and the
aggregator need their own copy; each site only trains on its own Dirichlet share of it.
"""
from __future__ import annotations

import argparse
import hashlib
import sys
import urllib.request
from pathlib import Path

DATASETS = {
    "cifar10": ("https://www.cs.toronto.edu/~kriz/cifar-10-python.tar.gz",
                "cifar-10-python.tar.gz",
                "c58f30108f718f92721af3b95e74349a"),  # public MD5 from the dataset page  # pragma: allowlist secret
}


def md5(path: Path) -> str:
    h = hashlib.md5()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("name", choices=sorted(DATASETS))
    ap.add_argument("--dest", default="~/fedfleet-data")
    a = ap.parse_args()
    url, fname, want = DATASETS[a.name]
    dest = Path(a.dest).expanduser()
    dest.mkdir(parents=True, exist_ok=True)
    out = dest / fname
    if out.is_file() and md5(out) == want:
        print(f"{out} already present and checked")
        return 0
    part = out.with_suffix(out.suffix + ".part")
    print(f"downloading {url}")
    urllib.request.urlretrieve(url, part)
    got = md5(part)
    if got != want:
        part.unlink()
        print(f"!! MD5 {got}, expected {want}; file removed")
        return 1
    part.rename(out)
    print(f"{out} ok (MD5 {got}); data-path=\"{out}\"")
    return 0


if __name__ == "__main__":
    sys.exit(main())
