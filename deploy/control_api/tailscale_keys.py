"""One-time Tailscale keys for sites that join FedFleet (task C2).

When the operator approves a join request, the control API mints one Tailscale auth key for
that site only: single use, valid for an hour, pre-approved, and carrying only the tags the
site gets (tag:guest-site plus its data-residency tag). The tailnet policy lets those tags
reach the aggregator's site port (9092) and nothing else.

The key is made with a Tailscale OAuth client that has only the auth_keys scope and only the tag
tag:fedfleet-joiner, which owns these tags (deploy/tailscale/policy.hujson), so even if its secret
leaked it could only add devices that reach the site port. The client must not carry the site tags
itself: Tailscale then allows only keys with all of them at once. The
secret is a root-only file handed to the control API by systemd (LoadCredential=tailscale-oauth),
as the Azure credential is handed to the elasticity controller:

    {"client_id": "...", "client_secret": "tskey-client-..."}

Without that file, joins still work, but the operator has to give the site Tailscale access
by hand; the startup kit then says so.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

API = "https://api.tailscale.com/api/v2"
GUEST_TAG = "tag:guest-site"
RESIDENCY_TAGS = {"apac": "tag:residency-apac", "eu": "tag:residency-eu"}
KEY_LIFETIME_S = 3600


class TailscaleError(RuntimeError):
    pass


def credential() -> dict | None:
    """The OAuth client from systemd's credential directory, or None if not configured."""
    cred = Path(os.environ.get("CREDENTIALS_DIRECTORY", "/nonexistent")) / "tailscale-oauth"
    try:
        c = json.loads(cred.read_text())
    except (OSError, json.JSONDecodeError):
        return None
    return c if c.get("client_id") and c.get("client_secret") else None


def _call(opener, req) -> dict:
    try:
        with opener(req, timeout=20) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")[:300]
        raise TailscaleError(f"Tailscale API {e.code}: {body}") from None
    except (urllib.error.URLError, OSError, json.JSONDecodeError) as e:
        raise TailscaleError(f"Tailscale API unreachable: {type(e).__name__}") from None


def mint_site_key(cred: dict, site: str, residency: str, opener=urllib.request.urlopen) -> dict:
    """A single-use, pre-approved, 1-hour auth key with the site's tags.

    Returns {"auth_key", "tags", "expires_s"}. The key itself is never logged or stored by
    FedFleet: it goes into the startup kit once."""
    if residency not in RESIDENCY_TAGS:
        raise TailscaleError(f"unknown residency {residency!r}")
    tags = [GUEST_TAG, RESIDENCY_TAGS[residency]]
    form = urllib.parse.urlencode({"client_id": cred["client_id"], "client_secret": cred["client_secret"],
                                   "grant_type": "client_credentials", "scope": "auth_keys",
                                   "tags": " ".join(tags)}).encode()
    token = _call(opener, urllib.request.Request(f"{API}/oauth/token", data=form, method="POST"))
    access = token.get("access_token")
    if not access:
        raise TailscaleError("Tailscale returned no access token")
    body = {"capabilities": {"devices": {"create": {"reusable": False, "ephemeral": False,
                                                    "preauthorized": True, "tags": tags}}},
            "expirySeconds": KEY_LIFETIME_S, "description": f"fedfleet join {site}"[:50]}
    req = urllib.request.Request(f"{API}/tailnet/-/keys", data=json.dumps(body).encode(), method="POST",
                                 headers={"Authorization": f"Bearer {access}",
                                          "Content-Type": "application/json"})
    key = _call(opener, req)
    if not str(key.get("key", "")).startswith("tskey-"):
        raise TailscaleError("Tailscale returned no auth key")
    return {"auth_key": key["key"], "tags": tags, "expires_s": KEY_LIFETIME_S}
