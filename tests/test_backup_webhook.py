"""blob_backup.py calls the report webhook after a rounds.jsonl upload (task 12.2), with no Azure."""
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "deploy" / "backup"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "deploy" / "azure_function"))
import blob_backup as bb  # noqa: E402


def test_run_folder_matches_the_report_names():
    import fedfleet_report as fr
    for blob in ("fedfleet-runs-e6/rounds.jsonl", "fedfleet-runs/e6-lead-b-1/rounds.jsonl"):
        assert bb.run_folder(blob) == fr.run_name(blob)
    assert bb.run_folder("fedfleet-runs/latest_checkpoint.pt") is None


def test_webhook_called_once_per_rounds_upload(tmp_path, monkeypatch):
    seen = []

    class H(BaseHTTPRequestHandler):
        def do_PUT(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(201)
            self.end_headers()

        def do_POST(self):
            q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            seen.append((urllib.parse.urlsplit(self.path).path, q["run"][0], q["code"][0]))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    home = tmp_path
    run = home / "fedfleet-runs-x"
    run.mkdir()
    (run / "rounds.jsonl").write_text('{"round": 1}\n')
    (run / "latest_checkpoint.pt").write_bytes(b"x")
    monkeypatch.setattr(bb, "put_blob", lambda base, sas, name, data, timeout: 201)
    monkeypatch.setenv("HOME", str(home))                 # candidates() looks under ~
    for v in ("http_proxy", "HTTP_PROXY", "https_proxy", "HTTPS_PROXY"):
        monkeypatch.delenv(v, raising=False)
    hook = f"http://127.0.0.1:{port}/api/round-complete?code=k"
    state = {}
    assert bb.run_once("https://a/c", "sv=1", state, home, 5, hook) == 2
    assert seen == [("/api/round-complete", "fedfleet-runs-x", "k")]
    assert bb.run_once("https://a/c", "sv=1", state, home, 5, hook) == 0      # unchanged: no call
    assert len(seen) == 1
    srv.shutdown()


def test_webhook_file_checked(tmp_path):
    f = tmp_path / "w"
    f.write_text("http://x/api/report\n")
    import pytest
    with pytest.raises(SystemExit):
        bb.read_webhook(str(f))
    f.write_text("https://app.azurewebsites.net/api/round-complete?code=abc\n")
    assert bb.read_webhook(str(f)).endswith("code=abc")
    assert bb.read_webhook(None) is None
    assert bb.read_webhook(str(tmp_path / "missing")) is None             # a missing file never stops the backup


def test_cluster_copies_are_backed_up_but_never_reported(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))         # candidates() expands ~
    for rel in ("fedfleet-cluster-backup/state/state.db", "fedfleet-cluster-backup/state/state_snapshot.json",
                "fedfleet-cluster-backup/runs/fedfleet-runs-x/rounds.jsonl",
                "fedfleet-cluster-backup/runs/fedfleet-runs-x/latest_checkpoint.pt",
                "fedfleet-cluster-backup/runs/fedfleet-runs-x/other.log"):
        f = tmp_path / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("x")
    names = {bb.blob_name(p, tmp_path) for p in bb.candidates(tmp_path)}
    assert "fedfleet-cluster-backup/state/state.db" in names
    assert "fedfleet-cluster-backup/runs/fedfleet-runs-x/rounds.jsonl" in names
    assert not any(n.endswith("other.log") for n in names)
    assert bb.run_folder("fedfleet-cluster-backup/runs/fedfleet-runs-x/rounds.jsonl") is None
    assert bb.run_folder("fedfleet-runs-x/rounds.jsonl") == "fedfleet-runs-x"
