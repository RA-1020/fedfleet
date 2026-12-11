#!/usr/bin/env bash
# Rebuild the FedFleet aggregator on a fresh Ubuntu 24.04 machine (task 2.9). Run as root on the
# new machine, from the repository copy at /home/ubuntu/fedfleet, after Tailscale is up:
#
#   sudo FF_MODE=drill /home/ubuntu/fedfleet/deploy/rebuild/install.sh
#   sudo FF_MODE=real  /home/ubuntu/fedfleet/deploy/rebuild/install.sh
#
# It installs everything the aggregator runs except the parts that carry its identity or other
# people's credentials, which deploy/rebuild/README.md restores or re-creates by hand:
#   packages   Prometheus (Ubuntu), Grafana (Grafana's APT repository), jq, sqlite3,
#              iptables-persistent, python3-venv
#   software   the project's virtual environment (Flower 1.38.0, PyTorch CPU) and the control API
#   services   SuperLink, control API, exporter, state snapshot, watchdog, patching (15.6);
#              Prometheus and Grafana listening on the Tailscale address only
#   firewall   the INPUT rules of deploy/perimeter/oracle-input.rules, saved for boot
#   secrets    a NEW origin key for the control API and a NEW Grafana admin password, both
#              root-only and never printed (decision 0002: secrets are regenerated, not restored)
# Left installed but switched off, because they need credentials this script never creates:
#   fedfleet-backup     needs ~/.fedfleet-blob-sas (in drill mode it must stay off: it would
#                       write the drill machine's files into the live backup container)
#   fedfleet-elastic    needs /etc/fedfleet/azure-sp.json and elastic.env
#   cloudflared, k3s    not installed here (README.md, "After a real loss")
# The TLS certificate, the state database, the run folders, the backbone and the public test set
# are put in place by scripts/rebuild_drill.sh (drill) or by hand (README.md) before the
# SuperLink is started; this script starts it only if the certificate is already there.
# Idempotent: running it again changes nothing that is already right.
set -euo pipefail
MODE="${FF_MODE:-}"
case "$MODE" in drill|real) ;; *) echo "set FF_MODE=drill or FF_MODE=real" >&2; exit 2 ;; esac
[ "$(id -u)" = 0 ] || { echo "run as root (sudo)" >&2; exit 1; }
U="${FF_USER:-ubuntu}"
H="/home/$U"
R="$H/fedfleet"
[ -f "$R/pyproject.toml" ] || { echo "no repository at $R" >&2; exit 1; }
TS="$(tailscale ip -4 2>/dev/null | head -1)"
[[ "$TS" =~ ^100\.[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "Tailscale has no IPv4 address yet" >&2; exit 1; }
LIVE_TS="100.69.230.89"           # the live aggregator's address, written into the repo's unit files
ARCH="$(uname -m)"
step() { echo "== $(date -u +%T) $*"; }
step "rebuild ($MODE) on $(hostname), $ARCH, Tailscale $TS"

export DEBIAN_FRONTEND=noninteractive
step "packages"
echo "iptables-persistent iptables-persistent/autosave_v4 boolean false" | debconf-set-selections
echo "iptables-persistent iptables-persistent/autosave_v6 boolean false" | debconf-set-selections
install -d -m 0755 /etc/apt/keyrings
if [ ! -f /etc/apt/keyrings/grafana.gpg ]; then
  curl -fsSL https://apt.grafana.com/gpg.key | gpg --dearmor -o /etc/apt/keyrings/grafana.gpg
fi
echo "deb [signed-by=/etc/apt/keyrings/grafana.gpg] https://apt.grafana.com stable main" > /etc/apt/sources.list.d/grafana.list
apt-get update -q
apt-get install -y -q python3-venv python3-pip jq sqlite3 iptables-persistent prometheus grafana \
  unattended-upgrades needrestart >/dev/null
# Prometheus must not start on the package's default address before it is configured.
systemctl stop prometheus || true

step "virtual environment (Flower, PyTorch CPU, control API)"
sudo -u "$U" -H bash -c "
  set -euo pipefail
  cd '$R'
  [ -x .venv/bin/python ] || python3 -m venv .venv
  .venv/bin/pip install -q --upgrade pip
  if [ '$ARCH' = x86_64 ]; then
    .venv/bin/pip install -q torch --index-url https://download.pytorch.org/whl/cpu   # no CUDA
  fi
  .venv/bin/pip install -q -e .
  .venv/bin/pip install -q -r deploy/control_api/requirements.txt
  .venv/bin/flwr --version | head -1
"

step "folders and the flwr connection used by the control API, watchdog and controller"
for d in fedfleet-state fedfleet-state-backup fedfleet-audit fedfleet-elastic fedfleet-watchdog .flwr; do
  install -d -o "$U" -g "$U" -m 0755 "$H/$d"
done
cat > "$H/.flwr/config.toml" <<EOF
[superlink.fedfleet-vm]
address = "$TS:8000"
root-certificates = "$R/certificates/ca.pem"
EOF
chown "$U:$U" "$H/.flwr/config.toml"

step "secrets (new, root-only, not printed)"
install -d -m 0755 /etc/fedfleet
if ! grep -q '^FEDFLEET_ORIGIN_KEY=' /etc/fedfleet/control-api.env 2>/dev/null; then
  ( umask 077; printf 'FEDFLEET_ORIGIN_KEY=%s\n' "$(openssl rand -hex 32)" > /etc/fedfleet/control-api.env )
  echo "   new origin key in /etc/fedfleet/control-api.env (the gateway must be given it after a real loss)"
fi
# The control API reads alert state from Prometheus, which listens on this machine's Tailscale address.
sed -i '/^FEDFLEET_PROMETHEUS=/d' /etc/fedfleet/control-api.env
printf 'FEDFLEET_PROMETHEUS=http://%s:9090\n' "$TS" >> /etc/fedfleet/control-api.env
chmod 600 /etc/fedfleet/control-api.env

step "systemd units (the repo's, with this machine's Tailscale address)"
unit() {  # unit SRC: install into /etc/systemd/system with the live address replaced
  sed "s/$LIVE_TS/$TS/g" "$1" > "/etc/systemd/system/$(basename "$1")"
}
unit "$R/deploy/oracle/fedfleet-superlink.service"
unit "$R/deploy/control_api/fedfleet-control-api.service"
unit "$R/deploy/monitoring/fedfleet-exporter.service"
unit "$R/deploy/backup/fedfleet-backup.service"
unit "$R/deploy/backup/fedfleet-state-snapshot.service"
unit "$R/deploy/backup/fedfleet-state-snapshot.timer"
unit "$R/deploy/watchdog/fedfleet-watchdog.service"
unit "$R/deploy/watchdog/fedfleet-watchdog.timer"
unit "$R/deploy/elastic/fedfleet-elastic.service"
# The exporter's certificate check is for the k3s cluster's SuperLink, which is not rebuilt here.
sed -i 's/ --cluster-superlink [0-9.:]*//' /etc/systemd/system/fedfleet-exporter.service
systemctl daemon-reload

step "Prometheus and Grafana (Tailscale address only)"
sed "s/$LIVE_TS/$TS/g" "$R/deploy/monitoring/prometheus.yml" > /etc/prometheus/prometheus.yml
install -m 0644 "$R/deploy/monitoring/fedfleet-alerts.yml" /etc/prometheus/fedfleet-alerts.yml
printf 'ARGS="--web.listen-address=%s:9090"\n' "$TS" > /etc/default/prometheus
install -d /etc/systemd/system/prometheus.service.d
sed "s/$LIVE_TS/$TS/g" "$R/deploy/monitoring/prometheus-wait-tailscale.conf" \
  > /etc/systemd/system/prometheus.service.d/10-wait-tailscale.conf
promtool check config /etc/prometheus/prometheus.yml >/dev/null
sed "s/$LIVE_TS/$TS/g" "$R/deploy/monitoring/grafana-datasource.yaml" > /etc/grafana/provisioning/datasources/fedfleet.yaml
install -m 0644 "$R/deploy/monitoring/grafana-dashboards.yaml" /etc/grafana/provisioning/dashboards/fedfleet.yaml
install -d -o grafana -g grafana /var/lib/grafana/dashboards
install -m 0644 -o grafana -g grafana "$R/deploy/monitoring/fedfleet-dashboard.json" /var/lib/grafana/dashboards/
# Grafana's own settings by environment (grafana-server reads /etc/default/grafana-server).
sed -i '/^GF_SERVER_HTTP_ADDR=/d' /etc/default/grafana-server
echo "GF_SERVER_HTTP_ADDR=$TS" >> /etc/default/grafana-server
# Grafana's package unit restricts the socket families its process may use, which keeps `ip`
# (netlink) from working inside it: the wait must run outside that sandbox ("+"), or it never sees
# the address and the start times out (found in the drill of 3 Dec 2026). The first start also
# builds Grafana's database, so it gets a longer start limit than systemd's 90 s.
install -d /etc/systemd/system/grafana-server.service.d
cat > /etc/systemd/system/grafana-server.service.d/10-wait-tailscale.conf <<EOF
[Unit]
After=tailscaled.service network-online.target
Wants=network-online.target

[Service]
ExecStartPre=+/usr/bin/timeout 120 /bin/sh -c 'until ip -4 addr show dev tailscale0 2>/dev/null | grep -q "inet $TS/"; do sleep 2; done'
TimeoutStartSec=180
Restart=on-failure
RestartSec=10
EOF
systemctl daemon-reload
systemctl enable prometheus grafana-server >/dev/null 2>&1
# Started without waiting: a slow start is reported by the check at the end, not fatal here.
systemctl restart --no-block prometheus grafana-server
if [ ! -f /root/grafana-admin-password ]; then
  for _ in $(seq 1 150); do curl -fs "http://$TS:3000/api/health" >/dev/null && break; sleep 2; done
  ( umask 077; openssl rand -base64 24 | tr -d '\n' > /root/grafana-admin-password )
  grafana-cli --homepath /usr/share/grafana --config /etc/grafana/grafana.ini \
    admin reset-admin-password "$(cat /root/grafana-admin-password)" >/dev/null 2>&1 \
    && echo "   new Grafana admin password in /root/grafana-admin-password" \
    || echo "   !! could not set the Grafana admin password (default admin/admin until changed)"
fi

step "host firewall (deploy/perimeter/oracle-input.rules)"
{
  echo "*filter"; echo ":INPUT ACCEPT [0:0]"; echo ":FORWARD ACCEPT [0:0]"; echo ":OUTPUT ACCEPT [0:0]"
  grep '^-A INPUT ' "$R/deploy/perimeter/oracle-input.rules"
  echo "COMMIT"
} > /etc/iptables/rules.v4.fedfleet
iptables-restore --test < /etc/iptables/rules.v4.fedfleet
install -m 0640 /etc/iptables/rules.v4.fedfleet /etc/iptables/rules.v4
rm -f /etc/iptables/rules.v4.fedfleet
# Live: append each rule that is missing, after tailscaled's own jump (ts-input) at the top, as on
# the live aggregator. Not iptables-restore: that would drop ts-input and, with it, this session.
# At boot netfilter-persistent loads rules.v4 first and tailscaled then inserts ts-input above it.
while read -r line; do
  rule="${line#-A INPUT }"
  # shellcheck disable=SC2086  # the rule's words, split on purpose
  iptables -C INPUT $rule 2>/dev/null || iptables -A INPUT $rule
done < <(grep '^-A INPUT ' "$R/deploy/perimeter/oracle-input.rules")
systemctl enable netfilter-persistent >/dev/null 2>&1

step "patching (15.6)"
"$R/deploy/patching/install.sh" agg >/dev/null

step "services"
systemctl enable fedfleet-superlink fedfleet-control-api fedfleet-exporter \
  fedfleet-state-snapshot.timer fedfleet-watchdog.timer >/dev/null 2>&1
systemctl disable --now fedfleet-elastic >/dev/null 2>&1 || true
if [ "$MODE" = drill ]; then
  systemctl disable --now fedfleet-backup >/dev/null 2>&1 || true
  echo "   drill: fedfleet-backup left off (it would write into the live backup container)"
elif [ -f "$H/.fedfleet-blob-sas" ]; then
  systemctl enable --now fedfleet-backup >/dev/null 2>&1
else
  echo "   fedfleet-backup installed, off until ~/.fedfleet-blob-sas exists (README.md)"
fi
if [ -f "$R/certificates/server.pem" ] && [ -f "$R/certificates/server.key" ] && [ -f "$R/certificates/ca.pem" ]; then
  systemctl restart fedfleet-superlink
  systemctl restart fedfleet-control-api fedfleet-exporter
  systemctl start fedfleet-state-snapshot.timer fedfleet-watchdog.timer
else
  echo "   SuperLink not started: no certificate in $R/certificates yet (README.md)"
fi

step "check"
sleep 5
for s in fedfleet-superlink fedfleet-control-api fedfleet-exporter prometheus grafana-server \
         fedfleet-state-snapshot.timer fedfleet-watchdog.timer fedfleet-patch-status.timer \
         fedfleet-backup fedfleet-elastic; do
  printf '   %-32s %s\n' "$s" "$(systemctl is-active "$s" 2>/dev/null || true)"
done
for p in 8000 9092 8088 9101 9090 3000; do
  a="$(ss -ltnH "sport = :$p" | awk '{print $4}' | head -1)"
  printf '   port %-5s %s\n' "$p" "${a:-not listening}"
done
step "done"
