"""The cluster SuperLink's served-certificate expiry in the exporter (task 2.7)."""
import ssl
import subprocess
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "deploy" / "monitoring"))
import fedfleet_exporter as ex  # noqa: E402


def test_cert_days_left_from_a_live_handshake(tmp_path):
    key, crt = tmp_path / "k.pem", tmp_path / "c.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes",
                    "-keyout", key, "-out", crt, "-subj", "/CN=fedfleet-superlink", "-days", "20"],
                   check=True, capture_output=True)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(crt, key)
    import socket
    srv = socket.create_server(("127.0.0.1", 0))
    port = srv.getsockname()[1]

    def serve():
        for _ in range(2):
            conn, _ = srv.accept()
            try:
                ctx.wrap_socket(conn, server_side=True).close()
            except OSError:
                conn.close()
    threading.Thread(target=serve, daemon=True).start()
    end = ssl.cert_time_to_seconds(subprocess.run(["openssl", "x509", "-in", crt, "-noout", "-enddate"],
                                                  capture_output=True, text=True).stdout.strip().split("=", 1)[1])
    text = ex.cert_text(("127.0.0.1", port), now=end - 5 * 86400)
    assert f"fedfleet_cluster_superlink_cert_expiry_timestamp_seconds {float(end)!r}" in text
    assert "fedfleet_cluster_superlink_cert_days_left 5.0" in text
    srv.close()


def test_nothing_when_unset_or_unreachable():
    assert ex.cert_text(None) == ""
    assert ex.cert_text(("127.0.0.1", 9)) == ""


def test_joined_sites_keep_separate_labels():
    from fedfleet_exporter import site_label
    assert site_label({"site": 2, "node": 9}) == "2"
    assert site_label({"site": None, "node": 123}) == "node-123"
    assert site_label({"site": None, "node": 456}) != site_label({"site": None, "node": 123})
    assert site_label({}) == "unknown"
