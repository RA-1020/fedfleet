"""Sign-in headers for scripts that call the gateway (e6_run.py, e9_compression.py).

With Cloudflare Access on: an Access service token from ~/.fedfleet-access-client-id and
~/.fedfleet-access-client-secret. Before Access, or as well during the switch-over: the shared
token file (default ~/.fedfleet-api-token).
"""
from __future__ import annotations

import os
from pathlib import Path


def gateway_headers(token_file: str | Path | None = None) -> dict:
    home = Path.home()
    cid = Path(os.environ.get("ACCESS_ID_FILE", home / ".fedfleet-access-client-id"))
    secret = Path(os.environ.get("ACCESS_SECRET_FILE", home / ".fedfleet-access-client-secret"))
    token = Path(token_file or os.environ.get("TOKEN_FILE", home / ".fedfleet-api-token")).expanduser()
    out = {}
    if cid.is_file() and secret.is_file():
        out["CF-Access-Client-Id"] = cid.read_text().strip()
        out["CF-Access-Client-Secret"] = secret.read_text().strip()
    if token.is_file():
        out["Authorization"] = f"Bearer {token.read_text().strip()}"
    if not out:
        raise SystemExit(f"no gateway credentials: {token} or the Access service token files")
    return out
