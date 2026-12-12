"""Sites joining (C2): join requests, approval, the startup kit, removal, Tailscale keys, setup."""
import io
import json
import subprocess
import sys
import time
import urllib.error
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
import test_control_api as base  # noqa: E402  (same fake home, app and stubs)
from fedfleet import site_cli, site_policy  # noqa: E402

api, c, KEY, HOME = base.api, base.c, base.KEY, base.HOME
sys.path.insert(0, str(ROOT / "deploy" / "control_api"))
import tailscale_keys  # noqa: E402


def make_site(tmp_path, name):
    pol = tmp_path / name / "policy.json"
    assert site_cli.main(["--policy", str(pol), "init", "--name", name]) == 0
    return pol, (pol.parent / "site.pub").read_text().strip()


@pytest.fixture
def fake_flwr(monkeypatch):
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        if cmd[1:3] == ["supernode", "register"]:
            assert Path(cmd[3]).read_text().startswith("ecdsa-sha2-nistp384 ")
            return subprocess.CompletedProcess(cmd, 0, '{"success": true, "node-id": 777}', "")
        if cmd[1:3] == ["supernode", "unregister"]:
            return subprocess.CompletedProcess(cmd, 0, "ok", "")
        raise AssertionError(cmd)
    monkeypatch.setattr(api.subprocess, "run", run)
    (ROOT / "certificates").mkdir(exist_ok=True)
    ca = ROOT / "certificates" / "ca.pem"
    created = not ca.exists()
    if created:
        ca.write_text("-----BEGIN CERTIFICATE-----\nTEST\n-----END CERTIFICATE-----\n")
    yield calls
    if created:
        ca.unlink()


def test_join_request_validation(tmp_path):
    _, pub = make_site(tmp_path, "clinic-v")
    ok = {"site": "clinic-v", "public_key": pub, "residency": "apac"}
    for bad, code in (({**ok, "site": "X"}, 422), ({**ok, "residency": "mars"}, 422),
                      ({**ok, "public_key": "ssh-ed25519 AAAA"}, 422),
                      ({**ok, "public_key": pub + "\nsecond line"}, 422)):
        assert c.post("/joins", json=bad, headers=KEY).status_code == code, bad
    from cryptography.hazmat.primitives import serialization as ser
    from cryptography.hazmat.primitives.asymmetric import ec
    p256 = ec.generate_private_key(ec.SECP256R1()).public_key().public_bytes(
        ser.Encoding.OpenSSH, ser.PublicFormat.OpenSSH).decode()
    r = c.post("/joins", json={**ok, "public_key": p256}, headers=KEY)
    assert r.status_code == 422 and "P-384" in r.json()["detail"]
    r = c.post("/joins", json=ok, headers=KEY)
    assert r.status_code == 201 and r.json()["status"] == "pending" and r.json()["fingerprint"].startswith("SHA256:")
    assert c.post("/joins", json=ok, headers=KEY).status_code == 409                      # same name
    assert c.post("/joins", json={**ok, "site": "clinic-w"}, headers=KEY).status_code == 409  # same key
    assert any(j["site"] == "clinic-v" for j in c.get("/joins", headers=KEY).json()["joins"])


def test_approve_gives_a_kit_once_and_site_setup_uses_it(tmp_path, fake_flwr, monkeypatch, capsys):
    pol, pub = make_site(tmp_path, "clinic-a")
    jid = c.post("/joins", json={"site": "clinic-a", "public_key": pub, "residency": "eu"}, headers=KEY).json()["id"]
    monkeypatch.setattr(api, "_mint_tailscale_key", lambda site, res: {
        "auth_key": "tskey-auth-ONE", "tags": ["tag:guest-site", f"tag:residency-{res}"], "expires_s": 3600})  # pragma: allowlist secret
    r = c.post(f"/joins/{jid}/approve", headers=KEY)
    assert r.status_code == 200, r.text
    kit = r.json()["kit"]
    assert kit["site"] == "clinic-a" and kit["node_id"] == "777" and kit["superlink"] == "fedfleet-agg:9092"
    assert kit["tailscale"]["tags"] == ["tag:guest-site", "tag:residency-eu"]
    assert kit["ca_pem"].startswith("-----BEGIN CERTIFICATE-----")
    assert c.post(f"/joins/{jid}/approve", headers=KEY).status_code == 409                # decided already
    stored = (api.SITES_DIR / "joins" / f"{jid}.json").read_text()
    assert "tskey-auth-ONE" not in stored and "tskey" not in (api.SITES_DIR / "registry.json").read_text()
    assert "tskey" not in (HOME / "audit.jsonl").read_text()
    # sites list shows the name
    monkeypatch.setattr(api, "_flwr_json", lambda *a: {"nodes": [{"node-id": "777", "status": "online"}]})
    api._flwr_invalidate()
    site = c.get("/sites", headers=KEY).json()["sites"][0]
    assert site["name"] == "clinic-a" and site["joined"] and site["residency"] == "eu"
    # the site sets itself up from the kit
    kit_file = tmp_path / "kit.json"
    kit_file.write_text(json.dumps(kit))
    assert site_cli.main(["--policy", str(pol), "setup", "--kit", str(kit_file)]) == 0
    out = capsys.readouterr().out
    assert "--auth-key=tskey-auth-ONE" in out and "--advertise-tags=tag:guest-site,tag:residency-eu" in out
    script = (pol.parent / "run-site.sh").read_text()
    assert "--superlink fedfleet-agg:9092" in script and "site.key" in script and "policy-path=" in script
    assert "tskey" not in script and oct((pol.parent / "site.key").stat().st_mode & 0o777) == "0o600"
    # a kit for another key, or an expired one, is refused
    other, _ = make_site(tmp_path, "clinic-a-2")
    other_policy = site_policy.load(other)
    other_policy["site"] = "clinic-a"
    site_policy.save(other, other_policy)
    assert site_cli.main(["--policy", str(other), "setup", "--kit", str(kit_file)]) == 1
    assert "different key" in capsys.readouterr().out
    kit["tailscale"]["valid_until"] = time.time() - 1
    kit_file.write_text(json.dumps(kit))
    assert site_cli.main(["--policy", str(pol), "setup", "--kit", str(kit_file)]) == 1
    # removal unregisters the node
    r = c.post("/sites/clinic-a/remove", headers=KEY)
    assert r.status_code == 200 and fake_flwr[-1][1:4] == ["supernode", "unregister", "777"]
    assert c.post("/sites/clinic-a/remove", headers=KEY).status_code == 404


def test_without_tailscale_client_the_kit_says_so_and_reject(tmp_path, fake_flwr, monkeypatch):
    _, pub = make_site(tmp_path, "clinic-b")
    jid = c.post("/joins", json={"site": "clinic-b", "public_key": pub, "residency": "apac"}, headers=KEY).json()["id"]
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(tmp_path / "none"))
    r = c.post(f"/joins/{jid}/approve", headers=KEY)
    assert r.status_code == 200 and r.json()["kit"]["tailscale"] is None and "by hand" in r.json()["note"]
    _, pub2 = make_site(tmp_path, "clinic-c")
    jid2 = c.post("/joins", json={"site": "clinic-c", "public_key": pub2, "residency": "apac"}, headers=KEY).json()["id"]
    assert c.post(f"/joins/{jid2}/reject", headers=KEY).json()["status"] == "rejected"
    assert c.post("/joins/zz/approve", headers=KEY).status_code == 404
    assert c.post(f"/joins/{jid2}/maybe", headers=KEY).status_code == 422


def test_failed_tailscale_mint_registers_nothing(tmp_path, fake_flwr, monkeypatch):
    _, pub = make_site(tmp_path, "clinic-d")
    jid = c.post("/joins", json={"site": "clinic-d", "public_key": pub, "residency": "apac"}, headers=KEY).json()["id"]

    def boom(site, res):
        raise api.HTTPException(502, "could not make the site's Tailscale key: Tailscale API 403")
    monkeypatch.setattr(api, "_mint_tailscale_key", boom)
    assert c.post(f"/joins/{jid}/approve", headers=KEY).status_code == 502
    assert not any(cmd[1:3] == ["supernode", "register"] for cmd in fake_flwr)
    assert json.loads((api.SITES_DIR / "joins" / f"{jid}.json").read_text())["status"] == "pending"


class FakeTS:
    def __init__(self, fail=None):
        self.reqs, self.fail = [], fail

    def __call__(self, req, timeout=20):
        self.reqs.append(req)
        if self.fail and req.full_url.endswith(self.fail):
            raise urllib.error.HTTPError(req.full_url, 403, "no", {}, io.BytesIO(b'{"message":"tag not allowed"}'))
        body = {"access_token": "tok"} if req.full_url.endswith("/oauth/token") else {"key": "tskey-auth-XYZ"}
        return io.BytesIO(json.dumps(body).encode())


def test_tailscale_minting_requests():
    fake = FakeTS()
    out = tailscale_keys.mint_site_key({"client_id": "id", "client_secret": "sec"}, "clinic-a", "apac", opener=fake)
    assert out == {"auth_key": "tskey-auth-XYZ", "tags": ["tag:guest-site", "tag:residency-apac"], "expires_s": 3600}  # pragma: allowlist secret
    tok, key = fake.reqs
    form = tok.data.decode()
    assert tok.full_url == "https://api.tailscale.com/api/v2/oauth/token" and "scope=auth_keys" in form
    assert "tags=tag%3Aguest-site+tag%3Aresidency-apac" in form and "client_secret=sec" in form
    assert key.full_url.endswith("/tailnet/-/keys") and key.headers["Authorization"] == "Bearer tok"
    create = json.loads(key.data)["capabilities"]["devices"]["create"]
    assert create == {"reusable": False, "ephemeral": False, "preauthorized": True,
                      "tags": ["tag:guest-site", "tag:residency-apac"]}
    assert json.loads(key.data)["expirySeconds"] == 3600
    with pytest.raises(tailscale_keys.TailscaleError, match="403.*tag not allowed"):
        tailscale_keys.mint_site_key({"client_id": "i", "client_secret": "s"}, "x", "eu", opener=FakeTS(fail="/keys"))
    with pytest.raises(tailscale_keys.TailscaleError, match="residency"):
        tailscale_keys.mint_site_key({"client_id": "i", "client_secret": "s"}, "x", "mars", opener=FakeTS())


def test_credential_file(tmp_path, monkeypatch):
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(tmp_path))
    assert tailscale_keys.credential() is None
    (tmp_path / "tailscale-oauth").write_text('{"client_id": "a", "client_secret": "b"}')
    assert tailscale_keys.credential() == {"client_id": "a", "client_secret": "b"}


def test_site_without_partition_id(tmp_path):
    """A joined site has no partition-id: described models run, built-in tasks are refused clearly."""
    from types import SimpleNamespace
    import numpy as np
    from fedfleet import client_app
    from fedfleet.spec import check
    assert client_app._site_number(SimpleNamespace(node_config={})) == -1
    assert client_app._site_number(SimpleNamespace(node_config={"partition-id": 2})) == 2
    pol, _ = make_site(tmp_path, "clinic-p")
    rng = np.random.default_rng(0)
    np.savez(tmp_path / "d.npz", x=rng.normal(size=(50, 4)).astype(np.float32), y=rng.integers(0, 2, 50))
    spec = {"name": "m", "input": [4], "classes": ["a", "b"], "layers": [{"type": "linear", "out": 2}]}
    (tmp_path / "m.json").write_text(json.dumps(spec))
    assert site_cli.main(["--policy", str(pol), "add-dataset", "tab", str(tmp_path / "d.npz"), "--format", "npz"]) == 0
    assert site_cli.main(["--policy", str(pol), "approve", str(tmp_path / "m.json"), "--yes"]) == 0
    node = {"policy-path": str(pol)}
    run = {"task": "model-spec", "model-spec": check(spec)["json"], "dataset": "tab", "head-only": False,
           "batch-size": 16}
    *_, train_loader, _ = client_app._build(SimpleNamespace(run_config=run, node_config=node))
    assert len(train_loader.dataset) == 40
    open_policy = tmp_path / "open.json"
    site_policy.save(open_policy, {"site": "x", "datasets": {}, "approved_specs": {}})   # built-ins allowed
    with pytest.raises(site_policy.SitePolicyError, match="no partition-id"):
        client_app._build(SimpleNamespace(run_config={"task": "cifar10-cnn", "head-only": True, "data-path": ""},
                                          node_config={"policy-path": str(open_policy)}))


def test_site_prints_the_fingerprint_the_operator_sees(tmp_path, capsys):
    pol = tmp_path / "s" / "policy.json"
    assert site_cli.main(["--policy", str(pol), "init", "--name", "hospital-a"]) == 0
    capsys.readouterr()
    assert site_cli.main(["--policy", str(pol), "public-key"]) == 0
    key_line, fp_line = capsys.readouterr().out.strip().splitlines()
    import app as api
    assert fp_line == f"fingerprint: {api._check_site_key(key_line)}"   # what the Sites page shows
