#!/usr/bin/env bash
# WireGuard fallback between the aggregator and the Azure site (task 2.5), for when Tailscale is
# down on the Azure site. A direct tunnel, 10.99.0.1 (aggregator) <-> 10.99.0.2 (site), carries
# site 2's connection to the SuperLink's fleet port; nothing else crosses it.
#
#   sudo wg-fallback.sh keygen                          once per machine; prints the PUBLIC key
#   sudo wg-fallback.sh up site <aggregator public key> on the Azure site (listens on UDP 51820)
#   sudo wg-fallback.sh up agg  <site public key> <site public IP>   on the aggregator
#   sudo wg-fallback.sh status | down
#
# Only the Azure site listens; the aggregator dials out to it, so Oracle's security list and the
# aggregator's firewall need no opening (the reply is ESTABLISHED). The Azure NSG must admit UDP
# 51820 from the aggregator's public IP only (README.md). On the aggregator, traffic arriving on the
# tunnel for 10.99.0.1:9092 is forwarded to the SuperLink, which listens on the Tailscale address;
# on the site, an /etc/hosts line points fedfleet-agg at 10.99.0.1, so the site's own certificate
# check (DNS:fedfleet-agg) still passes. Private keys are made on each machine and never leave it.
# `up` schedules its own `down` after TTL (default 30m; TTL=0 keeps it), so a forgotten tunnel goes
# away. Nothing is written to /etc/iptables/rules.v4: a reboot also removes everything.
# DRY=1 prints the commands instead of running them.
set -euo pipefail
IF=wgff
KEY=/etc/wireguard/fedfleet.key
PORT=51820
AGG_IP=10.99.0.1
SITE_IP=10.99.0.2
TTL="${TTL:-30m}"
HOSTS_TAG="# fedfleet wireguard fallback"
run() { if [ "${DRY:-0}" = 1 ]; then echo "+ $*"; else "$@"; fi; }
need_root() { [ "${DRY:-0}" = 1 ] || [ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }; }
pubkey_ok() { [[ "$1" =~ ^[A-Za-z0-9+/]{42}[AEIMQUYcgkosw480]=$ ]]; }
self="$(readlink -f "$0")"

case "${1:-}" in
  keygen)
    need_root
    [ -e "$KEY" ] && { echo "$KEY exists; its public key:"; wg pubkey < "$KEY"; exit 0; }
    run install -d -m 700 /etc/wireguard
    if [ "${DRY:-0}" = 1 ]; then echo "+ wg genkey > $KEY (mode 600)"; exit 0; fi
    (umask 077; wg genkey > "$KEY")
    echo "public key (send this one):"; wg pubkey < "$KEY"
    ;;
  up)
    need_root
    role="${2:-}"; peer="${3:-}"
    pubkey_ok "$peer" || { echo "the peer's public key looks wrong"; exit 2; }
    [ "$role" = site ] || [ "$role" = agg ] || { echo "usage: up site|agg ..."; exit 2; }
    endpoint="${4:-}"
    if [ "$role" = agg ] && ! [[ "$endpoint" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]]; then
      echo "usage: up agg <site public key> <site public IP>"; exit 2
    fi
    [ -r "$KEY" ] || [ "${DRY:-0}" = 1 ] || { echo "no $KEY; run keygen first"; exit 1; }
    ip link show "$IF" >/dev/null 2>&1 && { echo "$IF is already up; run down first"; exit 1; }
    run ip link add "$IF" type wireguard
    case "$role" in
      site)
        run wg set "$IF" listen-port "$PORT" private-key "$KEY" peer "$peer" allowed-ips "$AGG_IP/32"
        run ip address add "$SITE_IP/30" dev "$IF"
        run ip link set "$IF" up
        if [ "${DRY:-0}" = 1 ]; then echo "+ echo '$AGG_IP fedfleet-agg $HOSTS_TAG' >> /etc/hosts"
        else echo "$AGG_IP fedfleet-agg $HOSTS_TAG" >> /etc/hosts; fi
        ;;
      agg)
        ts="$(tailscale ip -4 2>/dev/null | head -n1 || true)"; [ -n "$ts" ] || ts=100.69.230.89
        run wg set "$IF" private-key "$KEY" peer "$peer" endpoint "$endpoint:$PORT" \
          allowed-ips "$SITE_IP/32" persistent-keepalive 15
        run ip address add "$AGG_IP/30" dev "$IF"
        run ip link set "$IF" up
        run iptables -I INPUT 1 -i "$IF" -s "$SITE_IP" -p tcp --dport 9092 -j ACCEPT -m comment --comment wgff
        run iptables -t nat -I PREROUTING 1 -i "$IF" -s "$SITE_IP" -d "$AGG_IP" -p tcp --dport 9092 \
          -j DNAT --to-destination "$ts:9092" -m comment --comment wgff
        ;;
    esac
    if [ "$TTL" != 0 ]; then
      run systemd-run --quiet --unit "fedfleet-wgff-down-$(date +%s)" --on-active="$TTL" "$self" down
      echo "$IF up as $role; it comes down by itself in $TTL (TTL=0 to keep it)"
    else
      echo "$IF up as $role; it stays up until: $self down"
    fi
    ;;
  down)
    need_root
    run ip link del "$IF" 2>/dev/null || true
    while iptables -C INPUT -i "$IF" -s "$SITE_IP" -p tcp --dport 9092 -j ACCEPT -m comment --comment wgff 2>/dev/null; do
      run iptables -D INPUT -i "$IF" -s "$SITE_IP" -p tcp --dport 9092 -j ACCEPT -m comment --comment wgff
      [ "${DRY:-0}" = 1 ] && break
    done
    for r in $(iptables -t nat -S PREROUTING 2>/dev/null | grep -n -- '--comment wgff' | cut -d: -f1 | sort -rn); do
      run iptables -t nat -D PREROUTING "$((r - 1))"
    done
    if grep -qF "$HOSTS_TAG" /etc/hosts 2>/dev/null; then
      run sed -i "/$HOSTS_TAG/d" /etc/hosts
    fi
    echo "$IF down, its firewall rules and hosts line removed"
    ;;
  status)
    wg show "$IF" 2>/dev/null || echo "$IF is down"
    iptables -S INPUT 2>/dev/null | grep wgff || true
    iptables -t nat -S PREROUTING 2>/dev/null | grep wgff || true
    grep -F "$HOSTS_TAG" /etc/hosts || true
    ;;
  *) sed -n '2,24p' "$0"; exit 2 ;;
esac
