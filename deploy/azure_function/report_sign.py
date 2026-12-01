"""Signed round reports (task 12.2): Ed25519 over the report's canonical JSON.

The signing key's 32-byte seed lives only in the function's app setting REPORT_SIGNING_KEY (hex);
its public key is committed as deploy/azure_function/report_signing.pub, so anyone holding the
repository can check a report with scripts/verify_report.py. The envelope is

    {"report": {...}, "signature": {"alg": "Ed25519", "key_id": "<16 hex>", "signed": "report",
                                    "value": "<base64>"}}

The signature covers canonical(report): keys sorted, no spaces, UTF-8, floats as Python writes them.
"""
from __future__ import annotations

import base64
import hashlib
import json

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat


def canonical(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False).encode("utf-8")


def private_key(seed_hex: str) -> Ed25519PrivateKey:
    seed = bytes.fromhex(seed_hex.strip())
    if len(seed) != 32:
        raise ValueError("REPORT_SIGNING_KEY must be 32 bytes as 64 hex characters")
    return Ed25519PrivateKey.from_private_bytes(seed)


def public_hex(key: Ed25519PrivateKey | Ed25519PublicKey) -> str:
    pub = key.public_key() if isinstance(key, Ed25519PrivateKey) else key
    return pub.public_bytes(Encoding.Raw, PublicFormat.Raw).hex()


def key_id(pub_hex: str) -> str:
    return hashlib.sha256(bytes.fromhex(pub_hex)).hexdigest()[:16]


def sign(report: dict, seed_hex: str) -> dict:
    key = private_key(seed_hex)
    sig = key.sign(canonical(report))
    return {"report": report, "signature": {"alg": "Ed25519", "key_id": key_id(public_hex(key)),
                                            "signed": "report", "value": base64.b64encode(sig).decode()}}


def verify(envelope: dict, pub_hex: str) -> tuple[bool, str]:
    """(ok, reason). Checks the algorithm, that the key id matches the given public key, and the signature."""
    s = envelope.get("signature") or {}
    if s.get("alg") != "Ed25519" or s.get("signed") != "report" or "report" not in envelope:
        return False, "not a FedFleet signed report"
    if s.get("key_id") != key_id(pub_hex):
        return False, f"signed with key {s.get('key_id')}, expected {key_id(pub_hex)}"
    try:
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(pub_hex)).verify(
            base64.b64decode(s["value"]), canonical(envelope["report"]))
    except (InvalidSignature, ValueError):
        return False, "signature does not match the report"
    return True, f"valid, key {s['key_id']}"
