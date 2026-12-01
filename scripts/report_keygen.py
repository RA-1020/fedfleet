"""Make the report signing key (task 12.2). Run once, on the owner's Mac.

    python scripts/report_keygen.py

Writes the 32-byte seed (hex) to ~/.fedfleet-report-signing-key with mode 600, and the public key
to deploy/azure_function/report_signing.pub (commit that one). The seed is never printed: it goes
into the function's app settings straight from the file, as the README shows. Refuses to replace
an existing seed, since reports signed with it would then fail to verify against the new key.
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "deploy" / "azure_function"))
from report_sign import key_id, private_key, public_hex  # noqa: E402

SEED = Path.home() / ".fedfleet-report-signing-key"
PUB = ROOT / "deploy" / "azure_function" / "report_signing.pub"


def main() -> None:
    if SEED.exists():
        sys.exit(f"{SEED} exists; not replacing it (reports signed with it would no longer verify)")
    seed = os.urandom(32).hex()
    fd = os.open(SEED, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(seed + "\n")
    pub = public_hex(private_key(seed))
    PUB.write_text(pub + "\n")
    print(f"seed: {SEED} (mode 600, keep it off git and out of chat)")
    print(f"public key: {PUB.relative_to(ROOT)}, key id {key_id(pub)}")


if __name__ == "__main__":
    main()
