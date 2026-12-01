"""Check a signed round report (task 12.2) against the committed public key.

    python scripts/verify_report.py report.json [--pdf report.pdf] [--pub deploy/azure_function/report_signing.pub]

report.json is the envelope the function returns for format=signed or stores at
reports/<run>/report.json. With --pdf, the PDF's SHA-256 must equal the pdf_sha256 inside the
signed report. Exit code 0 only if everything checks out.
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "deploy" / "azure_function"))
from report_sign import verify  # noqa: E402


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("report", type=Path)
    p.add_argument("--pdf", type=Path)
    p.add_argument("--pub", type=Path, default=ROOT / "deploy" / "azure_function" / "report_signing.pub")
    a = p.parse_args()
    env = json.loads(a.report.read_text())
    ok, why = verify(env, a.pub.read_text().strip())
    print(f"signature: {why}")
    if ok and a.pdf:
        want = env["report"].get("pdf_sha256")
        have = hashlib.sha256(a.pdf.read_bytes()).hexdigest()
        ok = want == have
        print(f"pdf: {'matches the signed report' if ok else 'does NOT match the signed report'}")
    if ok:
        runs = env["report"].get("runs", [])
        print(f"report: {len(runs)} run(s), " + ", ".join(f"{r['run']} {r.get('rounds', '?')} rounds" for r in runs[:5]))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
