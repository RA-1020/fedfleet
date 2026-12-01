"""Signed reports, the PDF and the round-complete webhook (task 12.2), without Azure."""
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "deploy" / "azure_function"))
import report_pdf  # noqa: E402
import report_sign as rs  # noqa: E402

SEED = "11" * 32
REPORT = {"note": "Costs are list prices (test)", "generated_unix": 1796150000.5, "container": "c",
          "runs": [{"run": "e6-lead-b-1", "rounds": 3, "cost_basis": "logged", "final_acc": 0.5205, "resumes": 0,
                    "nodes_dropped": 0, "wall_seconds": 75.2, "provider_usd": 0.0008, "customer_usd": 0.0009,
                    "total_usd": 0.0017}, {"run": "bad (run)", "error": "HTTP 404"}]}


def test_sign_verify_and_tamper():
    env = rs.sign(REPORT, SEED)
    pub = rs.public_hex(rs.private_key(SEED))
    assert rs.verify(env, pub)[0]
    assert rs.verify(json.loads(json.dumps(env)), pub)[0]          # survives a JSON round trip
    bad = json.loads(json.dumps(env))
    bad["report"]["runs"][0]["total_usd"] = 0.0001
    assert rs.verify(bad, pub) == (False, "signature does not match the report")
    other = rs.public_hex(rs.private_key("22" * 32))
    assert not rs.verify(env, other)[0] and "expected" in rs.verify(env, other)[1]


def test_seed_checked():
    with pytest.raises(ValueError):
        rs.private_key("abcd")


def test_pdf_is_well_formed():
    pdf = report_pdf.render_pdf({**REPORT, "runs": REPORT["runs"] * 60}, "0123456789abcdef")
    assert pdf.startswith(b"%PDF-1.4") and pdf.rstrip().endswith(b"%%EOF")
    xref = int(pdf.rsplit(b"startxref", 1)[1].split()[0])
    assert pdf[xref:xref + 4] == b"xref"
    pages = pdf.count(b"/Type /Page ")
    assert pages >= 4 and f"({pages} / {pages}) Tj".encode() in pdf   # 120 runs, header repeated
    assert pdf.count(b"(Run) Tj") == pages
    assert b"bad \\(run\\)" in pdf                                    # parentheses escaped
    one = report_pdf.render_pdf({**REPORT, "runs": [{**REPORT["runs"][0], "per_round": [
        {"round": 1, "global_acc": 0.48, "global_loss": 1.5, "replied": 3, "asked": 3, "wall_seconds": 31.7,
         "provider_usd": 0.0003, "customer_usd": 0.0004, "total_usd": 0.0007}]}]})
    assert b"(Sites replied) Tj" in one and b"(3 of 3) Tj" in one and b"(FINAL ACCURACY) Tj" in one


def test_verify_script(tmp_path):
    env = rs.sign({**REPORT, "pdf_sha256": hashlib.sha256(b"pdf").hexdigest()}, SEED)
    (tmp_path / "r.json").write_text(json.dumps(env))
    (tmp_path / "r.pdf").write_bytes(b"pdf")
    (tmp_path / "k.pub").write_text(rs.public_hex(rs.private_key(SEED)))
    run = lambda *a: subprocess.run([sys.executable, str(ROOT / "scripts" / "verify_report.py"), *a],
                                    capture_output=True, text=True)
    good = run(str(tmp_path / "r.json"), "--pdf", str(tmp_path / "r.pdf"), "--pub", str(tmp_path / "k.pub"))
    assert good.returncode == 0 and "matches" in good.stdout
    (tmp_path / "r.pdf").write_bytes(b"other")
    assert run(str(tmp_path / "r.json"), "--pdf", str(tmp_path / "r.pdf"), "--pub", str(tmp_path / "k.pub")).returncode == 1


def test_round_complete_webhook(monkeypatch):
    func = pytest.importorskip("azure.functions")
    import function_app as fa
    monkeypatch.setenv("BLOB_SAS_URL", "https://a.blob.core.windows.net/runs?sv=x")
    monkeypatch.setenv("REPORT_SAS_URL", "https://a.blob.core.windows.net/reports?sv=y")
    monkeypatch.setenv("REPORT_SIGNING_KEY", SEED)
    monkeypatch.setattr(fa, "build_report", lambda sas, run=None: {**REPORT, "runs": REPORT["runs"][:1]})
    puts = {}
    monkeypatch.setattr(fa, "_put_blob", lambda sas, name, body, ct: puts.__setitem__(name, body))
    call = lambda run: fa.round_complete.build().get_user_function()(
        func.HttpRequest("POST", "/api/round-complete", params={"run": run}, body=b""))
    r = call("e6-lead-b-1")
    assert r.status_code == 200 and sorted(puts) == ["e6-lead-b-1/report.json", "e6-lead-b-1/report.pdf"]
    env = json.loads(puts["e6-lead-b-1/report.json"])
    assert rs.verify(env, rs.public_hex(rs.private_key(SEED)))[0]
    assert env["report"]["pdf_sha256"] == hashlib.sha256(puts["e6-lead-b-1/report.pdf"]).hexdigest()
    assert call("../etc").status_code == 400
    assert call("fedfleet-runs/a/../b").status_code == 400
    assert call("fedfleet-runs/e6-lead-b-1").status_code == 200        # nested run folders are allowed
    monkeypatch.delenv("REPORT_SIGNING_KEY")
    assert call("e6-lead-b-1").status_code == 500


def test_no_signing_key_in_repo():
    pub = ROOT / "deploy" / "azure_function" / "report_signing.pub"
    if pub.exists():
        assert len(pub.read_text().strip()) == 64
    assert not list(ROOT.rglob(".fedfleet-report-signing-key"))
