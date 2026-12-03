#!/usr/bin/env bash
# Rebuild-from-scratch drill (task 2.9), run from the Mac: the whole aggregator is rebuilt on a new,
# empty machine from three sources only (the repository, the off-site Blob backup and this Mac's
# CA, backbone and public test set) and proven by a training run, against a 60-minute target.
# The live aggregator is not touched; only the sites are pointed at the rebuilt one for the run.
#
#   scripts/rebuild_drill.sh all <name>    up + install + verify, with a timeline from the start
#   scripts/rebuild_drill.sh up            create the VM in fedfleet-rebuild-rg and join the tailnet
#   scripts/rebuild_drill.sh install       restore and run deploy/rebuild/install.sh on it (drill mode)
#   scripts/rebuild_drill.sh verify <name> sites to the rebuilt aggregator, a 2-round run through its
#                                          own control API, then the exporter, Prometheus and Grafana
#   scripts/rebuild_drill.sh back          sites back to the live aggregator
#   scripts/rebuild_drill.sh down          delete fedfleet-rebuild-rg (asks first)
#
# The VM is an ARM machine like the Oracle aggregator (Standard_B2ps_v2, Ubuntu 24.04 arm64) in site
# 2's region. If Azure refuses that size there, it falls back to an x86 B2s (REBUILD_X86=0 stops
# instead); the timeline records which was used.
# Before `up` (each drill; the key is spent and deleted): Tailscale admin console, Settings > Keys >
# Generate auth key: Reusable OFF, Expiration 1 day, Ephemeral ON, Pre-approved ON, tags
# tag:aggregator and tag:region-ap-indiasouthcentral. Save it to ~/.fedfleet-ts-rebuild-key, chmod
# 600. Start the sites first (scripts/cloud_up.sh). Needs `az login` and certificates/ca.key.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
export PATH="$PWD/.venv/bin:$PATH"
CMD="${1:-}"; shift || true

AGG="${AGG:-fedfleet-agg}"
SITE="${SITE:-fedfleet-site2}"; SITE_RG="${SITE_RG:-fedfleet-rg}"; SITE_VM="${SITE_VM:-fedfleet-site2}"
ACCOUNT="${ACCOUNT:-fedfleetruns429}"; CONTAINER="${CONTAINER:-fedfleet-runs}"
RG="fedfleet-rebuild-rg"                        # fixed: `down` deletes exactly this group
VM="fedfleet-rebuild"; TS_HOSTNAME="fedfleet-rebuild"
ARM_SIZE="Standard_B2ps_v2"; ARM_IMAGE="Canonical:ubuntu-24_04-lts:server-arm64:latest"
X86_SIZE="Standard_B2s"; X86_IMAGE="Ubuntu2404"
SSH_PUB="${SSH_PUB:-$HOME/.ssh/fedfleet_ed25519.pub}"
KEY_FILE="$HOME/.fedfleet-ts-rebuild-key"
ENV_FILE="$HOME/.fedfleet-rebuild.env"          # what each step learnt and when
KH="$HOME/.ssh/fedfleet_rebuild_known_hosts"    # its own file: every new machine has a new host key
CONN="fedfleet-rebuild"                         # [superlink.fedfleet-rebuild] in ~/.flwr/config.toml
WORK=$(mktemp -d) || exit 1
chmod 700 "$WORK"
trap 'rm -rf "$WORK"' EXIT                       # the machine's private key passes through here

usage() { sed -n '2,24p' "$0" | sed 's/^# \{0,1\}//'; exit 1; }
now() { python3 -c 'import time; print(f"{time.time():.3f}")'; }
die() { echo "!! $*"; exit 1; }
rec() { printf '%s=%q\n' "$1" "$2" >> "$ENV_FILE"; }
# shellcheck disable=SC1090  # written by this script with printf %q
load_env() { [ -f "$ENV_FILE" ] || die "no drill recorded ($ENV_FILE); run: $0 up"; . "$ENV_FILE"; }
rb() {   # run a command on the rebuilt machine
  ssh -o ConnectTimeout=15 -o StrictHostKeyChecking=accept-new -o UserKnownHostsFile="$KH" "ubuntu@$RB_HOST" "$@"
}
check_name() { [[ "$1" =~ ^[a-z0-9][a-z0-9-]{0,39}$ ]] || die "name: 1-40 lower-case letters, digits or hyphens: $1"; }
mac_ip() {
  tailscale netcheck 2>/dev/null | sed -nE 's/^[[:space:]]*\* IPv4: yes, ([0-9]+\.[0-9]+\.[0-9]+\.[0-9]+):[0-9]+.*/\1/p' | head -1
}
online_count() {
  flwr supernode ls "$CONN" --format json 2>/dev/null | python3 -c '
import json, sys
try:
    print(sum(1 for n in json.load(sys.stdin).get("nodes", []) if n.get("status") == "online"))
except Exception:
    print(0)'
}

# ---------------------------------------------------------------------------------------- up
cmd_up() {
  local t0 loc size image out mip site_ip prefixes host ip
  t0=$(now)
  echo "== checks"
  az account show --output none 2>/dev/null || die "not signed in to Azure: az login"
  [ -f "$KEY_FILE" ] || die "no Tailscale key at $KEY_FILE (see the top of this script)"
  [ "$(stat -f %Lp "$KEY_FILE" 2>/dev/null || stat -c %a "$KEY_FILE")" = 600 ] || die "$KEY_FILE must be chmod 600"
  grep -Eq '^tskey-auth-[A-Za-z0-9-]+$' "$KEY_FILE" || die "$KEY_FILE does not hold one tskey-auth-... line"
  [ -f "$SSH_PUB" ] || die "no SSH public key at $SSH_PUB"
  [ "$(az group exists -n "$RG")" = false ] || die "$RG already exists (a drill machine is up?): $0 down"
  loc=$(az vm show -g "$SITE_RG" -n "$SITE_VM" --query location -o tsv 2>/dev/null) || loc=""
  [ -n "$loc" ] || die "could not read site 2's region"
  : > "$ENV_FILE"; rec T_START "$t0"; rec RB_LOCATION "$loc"
  python3 - "$KEY_FILE" "$TS_HOSTNAME" deploy/rebuild/first-boot.sh "$WORK/user-data" <<'PY' || die "could not prepare the first-boot script"
import sys
key = open(sys.argv[1]).read().strip()
s = open(sys.argv[3]).read()
for k, v in (("__TS_AUTHKEY__", key), ("__TS_HOSTNAME__", sys.argv[2])):
    assert k in s, k
    s = s.replace(k, v)
open(sys.argv[4], "w").write(s)
PY
  echo "== creating $RG and $VM in $loc"
  az group create -n "$RG" -l "$loc" --tags fedfleet-role=rebuild --output none || die "group create failed"
  size="$ARM_SIZE"; image="$ARM_IMAGE"
  create() {
    az vm create -g "$RG" -n "$VM" --image "$2" --size "$1" --admin-username ubuntu \
      --ssh-key-values "$SSH_PUB" --public-ip-sku Standard --nsg-rule NONE --os-disk-size-gb 30 \
      --custom-data "$WORK/user-data" --tags fedfleet-role=rebuild \
      --os-disk-delete-option Delete --nic-delete-option Delete --output none 2>"$WORK/create.err"
  }
  if ! create "$size" "$image"; then
    grep -Eo '(SkuNotAvailable|QuotaExceeded|OperationNotAllowed|InvalidParameter)[^.]*' "$WORK/create.err" | head -2 | sed 's/^/   /'
    [ "${REBUILD_X86:-1}" = 1 ] || die "ARM size refused and REBUILD_X86=0"
    echo "   ARM refused; falling back to x86 $X86_SIZE (the drill then also crosses architectures)"
    az vm delete -g "$RG" -n "$VM" --yes --output none 2>/dev/null || true
    size="$X86_SIZE"; image="$X86_IMAGE"
    create "$size" "$image" || { tail -3 "$WORK/create.err"; die "vm create failed (the group stays; $0 down removes it)"; }
  fi
  rm -f "$WORK/user-data" "$KEY_FILE"     # the key is spent by the first boot; keep no copy
  rec RB_SIZE "$size"; rec T_VM "$(now)"
  echo "   $size created; Tailscale key file deleted (one-off, now spent)"
  mip=$(mac_ip)
  site_ip=$(az vm list-ip-addresses -g "$SITE_RG" -n "$SITE_VM" \
            --query "[0].virtualMachine.network.publicIpAddresses[0].ipAddress" -o tsv 2>/dev/null)
  prefixes="${mip:+$mip/32}${site_ip:+ $site_ip/32}"
  if [ -n "$prefixes" ]; then
    # shellcheck disable=SC2086  # one or two prefixes, split on purpose
    az network nsg rule create -g "$RG" --nsg-name "${VM}NSG" -n tailscale-direct --priority 1000 \
       --direction Inbound --access Allow --protocol Udp --destination-port-ranges 41641 \
       --source-address-prefixes $prefixes --output none \
      && echo "   UDP 41641 admitted from this Mac and site 2 only" \
      || echo "   !! no Tailscale rule; paths will be relayed (slower, still works)"
  fi
  echo "== waiting for $TS_HOSTNAME on the tailnet (up to 5 min)"
  host=""; ip=""
  for _ in $(seq 1 60); do
    read -r host ip < <(tailscale status --json 2>/dev/null | python3 -c '
import json, sys
want = sys.argv[1]
peers = [p for p in json.load(sys.stdin).get("Peer", {}).values() if p.get("HostName") == want and p.get("Online")]
peers.sort(key=lambda p: p.get("Created", ""))
if peers:
    p = peers[-1]
    print(p["DNSName"].split(".")[0], [a for a in p["TailscaleIPs"] if "." in a][0])' "$TS_HOSTNAME") || true
    [ -n "$host" ] && break
    sleep 5
  done
  [ -n "$host" ] || die "$TS_HOSTNAME did not join; boot log: az vm boot-diagnostics get-boot-log -g $RG -n $VM"
  rec RB_HOST "$host"; rec RB_IP "$ip"; rec T_TAILNET "$(now)"
  echo "   $host ($ip) on the tailnet"
}

# ----------------------------------------------------------------------------------- install
cmd_install() {
  load_env
  local stage="$WORK/stage" blob="$WORK/blob" fqdn
  echo "== checks"
  [ -f certificates/ca.key ] && [ -f certificates/ca.pem ] || die "certificates/ca.key and ca.pem are needed (this Mac's CA)"
  [ -f backbone.pt ] || die "backbone.pt not found here"
  [ -f data/radioml_public_test.pt ] || die "data/radioml_public_test.pt not found here"
  rb true || die "$RB_HOST not reachable over Tailscale SSH"
  mkdir -p "$stage/fedfleet/certificates" "$stage/fedfleet/data" "$stage/fedfleet-state" "$blob"

  echo "== the off-site backup: every file in Blob container $CONTAINER"
  az storage blob download-batch --account-name "$ACCOUNT" --source "$CONTAINER" --destination "$blob" \
     --auth-mode key --only-show-errors --output none || die "Blob download failed"
  rec T_DOWNLOAD "$(now)"
  python3 - "$blob/fedfleet-state-backup" <<'PY' || die "the state snapshot failed its checks"
import hashlib, json, sqlite3, sys, time
d = sys.argv[1]
meta = json.load(open(f"{d}/state_snapshot.json"))
digest = hashlib.sha256(open(f"{d}/state.db", "rb").read()).hexdigest()
ok = sqlite3.connect(f"file:{d}/state.db?mode=ro", uri=True).execute("PRAGMA integrity_check").fetchone()[0]
print(f"   state snapshot {meta['size']:,} B, sha256 {'matches' if digest == meta['sha256'] else 'DIFFERS'}, "
      f"integrity {ok}, content {time.time() - meta['taken']:.0f} s old")
sys.exit(0 if digest == meta["sha256"] and ok == "ok" else 1)
PY
  echo "   $(find "$blob" -maxdepth 1 -name 'fedfleet-runs*' -type d | wc -l | tr -d ' ') run folders, $(du -sh "$blob" | cut -f1) in all"
  cp -p "$blob/fedfleet-state-backup/state.db" "$stage/fedfleet-state/state.db"
  cp -Rp "$blob"/fedfleet-runs* "$blob"/fedfleet-state-backup "$stage/"
  [ -d "$blob/fedfleet-audit" ] && cp -Rp "$blob/fedfleet-audit" "$stage/"
  [ -d "$blob/fedfleet-elastic" ] && cp -Rp "$blob/fedfleet-elastic" "$stage/"   # events.jsonl only
  cp -p backbone.pt "$stage/fedfleet/backbone.pt"
  cp -p data/radioml_public_test.pt "$stage/fedfleet/data/radioml_public_test.pt"

  echo "== TLS certificate for $RB_HOST ($RB_IP), signed by this Mac's CA (30 days)"
  fqdn=$(tailscale status --json | python3 -c '
import json, sys
for p in json.load(sys.stdin).get("Peer", {}).values():
    if p["DNSName"].split(".")[0] == sys.argv[1]:
        print(p["DNSName"].rstrip(".")); break' "$RB_HOST")
  ( cd "$stage/fedfleet/certificates" || exit 1
    openssl req -newkey ec -pkeyopt ec_paramgen_curve:P-384 -nodes -keyout server.key -out server.csr \
      -subj "/CN=$RB_HOST" 2>/dev/null || exit 1
    printf 'subjectAltName = DNS:%s%s, DNS:localhost, IP:%s, IP:127.0.0.1\nbasicConstraints = CA:FALSE\nkeyUsage = digitalSignature, keyEncipherment\nextendedKeyUsage = serverAuth\n' \
      "$RB_HOST" "${fqdn:+, DNS:$fqdn}" "$RB_IP" > server.ext
    openssl x509 -req -in server.csr -CA "$OLDPWD/certificates/ca.pem" -CAkey "$OLDPWD/certificates/ca.key" \
      -set_serial "0x$(openssl rand -hex 16)" -days 30 -out server.pem -extfile server.ext 2>/dev/null || exit 1
    rm -f server.csr server.ext; cp "$OLDPWD/certificates/ca.pem" ca.pem; chmod 600 server.key
  ) || die "certificate failed"

  echo "== copying the repository (committed HEAD $(git rev-parse --short HEAD)) and the restored files"
  git diff --quiet HEAD -- deploy scripts fedfleet pyproject.toml || echo "   !! uncommitted changes here are NOT copied (git archive HEAD)"
  rb 'mkdir -p ~/fedfleet' || die "mkdir failed"
  git archive --format=tar HEAD | rb 'tar -C ~/fedfleet -xf -' || die "repository copy failed"
  COPYFILE_DISABLE=1 tar -C "$stage" -cf - . | \
    rb 'tar -C ~ --warning=no-unknown-keyword -xf - && chmod 700 ~/fedfleet/certificates && chmod 600 ~/fedfleet/certificates/server.key ~/fedfleet-state/state.db' \
    || die "copy of restored files failed"
  rm -rf "$stage/fedfleet/certificates"          # the private key now exists only on the machine
  rec T_COPY "$(now)"

  echo "== deploy/rebuild/install.sh on $RB_HOST (drill mode; several minutes, mostly PyTorch)"
  rb 'sudo systemd-run --unit=fedfleet-rebuild-install --collect --wait --pipe --quiet \
        --setenv=FF_MODE=drill /home/ubuntu/fedfleet/deploy/rebuild/install.sh' | sed 's/^/   /'
  [ "${PIPESTATUS[0]}" = 0 ] || die "install.sh failed (see above; the machine stays for inspection)"
  rec T_INSTALL "$(now)"
}

# ------------------------------------------------------------------------------------ verify
cmd_verify() {
  local name="${1:-}"; check_name "$name"; load_env
  local stale n out
  echo "== connection $CONN for this Mac's flwr CLI"
  python3 - "$HOME/.flwr/config.toml" "$CONN" "$RB_HOST:8000" "$PWD/certificates/ca.pem" <<'PY' || die "could not write ~/.flwr/config.toml"
import re, shutil, sys
from pathlib import Path
p, name, addr, ca = Path(sys.argv[1]), sys.argv[2], sys.argv[3], sys.argv[4]
text = p.read_text() if p.exists() else ""
if p.exists():
    shutil.copy2(p, p.with_suffix(".toml.bak"))
text = re.sub(rf"(?ms)^\[superlink\.{re.escape(name)}\]\n.*?(?=^\[|\Z)", "", text).rstrip("\n")
text += f'\n\n[superlink.{name}]\naddress = "{addr}"\nroot-certificates = "{ca}"\n'
p.parent.mkdir(parents=True, exist_ok=True)
p.write_text(text.lstrip("\n"))
PY
  stale=$(flwr ls "$CONN" --format json 2>/dev/null | python3 -c '
import json, sys
try:
    runs = json.load(sys.stdin).get("runs", [])
except Exception:
    runs = []
print(" ".join(r["run-id"] for r in runs if str(r.get("status", "")).split(":")[0] in ("pending", "starting", "running")))')
  for id in $stale; do flwr stop "$id" "$CONN" >/dev/null 2>&1 && echo "   stopped run $id restored as active"; done

  echo "== sites to $RB_HOST"
  scripts/stop_local.sh >/dev/null; sleep 2
  out=$(scripts/run_sites.sh "$RB_HOST" 2 3); echo "$out" | sed 's/^/   /'
  grep -q "(insecure" <<<"$out" && die "a Mac site started without TLS keys"
  # shellcheck disable=SC2029  # RB_HOST expands here on purpose
  ssh -o ConnectTimeout=20 "ubuntu@$SITE" "sudo mkdir -p /etc/systemd/system/fedfleet-site.service.d && \
     printf '[Service]\nEnvironment=SITE_AGG=$RB_HOST\n' | sudo tee /etc/systemd/system/fedfleet-site.service.d/rebuild.conf >/dev/null && \
     sudo systemctl daemon-reload && sudo systemctl restart fedfleet-site" \
    && echo "   site 2 restarted against $RB_HOST (drop-in rebuild.conf)" || echo "   !! could not move site 2 (is its VM up? scripts/cloud_up.sh)"
  echo "== waiting for 3 sites (up to 3 min)"
  for i in $(seq 1 90); do
    n=$(online_count); [ "$n" -ge 3 ] && break
    if [ "$i" = 30 ]; then
      for pub in keys/site-*.pub; do
        [ -f "$pub" ] && flwr supernode register "$pub" "$CONN" --name "$(basename "$pub" .pub)" >/dev/null 2>&1 \
          && echo "   registered $(basename "$pub") (missing from the restored state)"
      done
    fi
    sleep 2
  done
  [ "$n" -ge 3 ] || die "only $n sites online after 3 min"
  rec T_SITES "$(now)"; echo "   3 sites online"

  echo "== a 2-round run through the rebuilt control API (origin key read on the machine, not shown)"
  # shellcheck disable=SC2029  # name was checked
  out=$(rb "k=\$(sudo sed -n 's/^FEDFLEET_ORIGIN_KEY=//p' /etc/fedfleet/control-api.env); \
            curl -sS -X POST http://127.0.0.1:8088/runs -H \"x-fedfleet-origin-key: \$k\" \
              -H 'content-type: application/json' -d '{\"name\":\"$name\",\"rounds\":2,\"min_nodes\":3,\"round_timeout\":120,\"auto_resume\":false}'")
  echo "   $out"
  [[ "$out" == *'"run_id"'* ]] || die "the control API did not start the run"
  rec T_RUN "$(now)"
  for _ in $(seq 1 120); do
    # shellcheck disable=SC2029
    n=$(rb "grep -c train_round_seconds ~/fedfleet-runs-$name/rounds.jsonl 2>/dev/null || true"); n=${n:-0}
    [ "$n" = 1 ] && [ -z "${T_ROUND1:-}" ] && T_ROUND1=$(now) && rec T_ROUND1 "$T_ROUND1"
    [ "$n" -ge 2 ] && break
    sleep 5
  done
  [ "$n" -ge 2 ] || die "only $n of 2 rounds after 10 min"
  rec T_DONE "$(now)"
  # shellcheck disable=SC2029
  rb "cat ~/fedfleet-runs-$name/rounds.jsonl" | python3 -c '
import json, sys
for l in sys.stdin:
    r = json.loads(l) if l.strip() else {}
    if "train_round_seconds" in r:
        rnd, acc, secs = r.get("round"), r.get("global_acc"), r["train_round_seconds"]
        got, asked = r.get("nodes_replied"), r.get("nodes_asked")
        print(f"   round {rnd}  acc {acc}  {secs} s  replies {got}/{asked}")'

  echo "== monitoring on the rebuilt machine"
  # shellcheck disable=SC2029
  rb "curl -s http://$RB_IP:9101/metrics | grep -c 'run=\"fedfleet-runs-$name\"' | sed 's/^/   exporter: series for the run: /'; \
      curl -s http://$RB_IP:9090/api/v1/targets | jq -r '.data.activeTargets[] | \"   prometheus target \\(.labels.job): \\(.health)\"'; \
      curl -s http://$RB_IP:3000/api/health | jq -r '\"   grafana: database \\(.database), version \\(.version)\"'; \
      for s in fedfleet-superlink fedfleet-control-api fedfleet-exporter prometheus grafana-server fedfleet-backup; do \
        printf '   %-22s %s\n' \$s \$(systemctl is-active \$s); done"
  load_env
  echo "== timeline (seconds from the start of up; target: under 3600)"
  python3 - "$T_START" "${T_VM:-0}" "${T_TAILNET:-0}" "${T_DOWNLOAD:-0}" "${T_COPY:-0}" "${T_INSTALL:-0}" \
            "${T_SITES:-0}" "${T_RUN:-0}" "${T_ROUND1:-0}" "${T_DONE:-0}" <<'PY'
import sys
t0, *ts = map(float, sys.argv[1:])
names = ["VM created", "on the tailnet", "Blob downloaded", "files copied", "install.sh done",
         "3 sites online", "run started (control API)", "first round done", "2 rounds done"]
for n, t in zip(names, ts):
    print(f"   {n:26s} {'-' if t == 0 else f'{t - t0:8.1f}'}")
PY
  echo "   machine: $RB_SIZE in $RB_LOCATION"
  echo "next: $0 back, then $0 down"
}

# -------------------------------------------------------------------------------------- back
cmd_back() {
  load_env
  echo "== sites back to $AGG"
  scripts/stop_local.sh >/dev/null; sleep 2
  scripts/run_sites.sh "$AGG" 2 3 | sed 's/^/   /'
  ssh -o ConnectTimeout=20 "ubuntu@$SITE" "sudo rm -f /etc/systemd/system/fedfleet-site.service.d/rebuild.conf && \
     sudo systemctl daemon-reload && sudo systemctl restart fedfleet-site" \
    && echo "   site 2 restarted against $AGG" || echo "   !! could not move site 2 back"
  rb 'sudo systemctl stop fedfleet-superlink' 2>/dev/null && echo "   SuperLink on $RB_HOST stopped"
}

# -------------------------------------------------------------------------------------- down
cmd_down() {
  [ "$(az group exists -n "$RG")" = true ] || { echo "$RG does not exist"; rm -f "$ENV_FILE" "$KH"; return 0; }
  [ "$(az group show -n "$RG" --query "tags.\"fedfleet-role\"" -o tsv)" = rebuild ] \
    || die "$RG is not tagged fedfleet-role=rebuild; not deleting it"
  echo "== resources in $RG:"
  az resource list -g "$RG" --query "[].{type:type, name:name}" -o tsv | sed 's/^/   /'
  printf 'delete all of them? type the group name to confirm: '
  local ans; read -r ans
  [ "$ans" = "$RG" ] || die "not confirmed; nothing deleted"
  if [ -f "$ENV_FILE" ]; then
    # shellcheck disable=SC1090
    . "$ENV_FILE"
    rb 'sudo systemd-run --quiet --on-active=2 /usr/bin/tailscale logout' >/dev/null 2>&1 \
      && echo "   the machine leaves the tailnet in 2 s" || echo "   not reachable; its ephemeral node expires on its own"
    sleep 4
  fi
  az group delete -n "$RG" --yes --output none || die "delete failed; check the portal"
  rm -f "$ENV_FILE" "$KH"
  echo "   $RG deleted"
}

case "$CMD" in
  up) cmd_up ;;
  install) cmd_install ;;
  verify) cmd_verify "$@" ;;
  all)
    name="${1:-}"; check_name "$name"; mkdir -p logs
    { cmd_up && cmd_install && cmd_verify "$name"; } 2>&1 | tee "logs/rebuild-$name.txt" ;;
  back) cmd_back ;;
  down) cmd_down ;;
  *) usage ;;
esac
