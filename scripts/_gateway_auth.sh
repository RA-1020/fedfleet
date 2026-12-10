# shellcheck shell=bash
# Sourced by the scripts that call the gateway (chaos.sh, standby.sh, api_restart_drill.sh).
# gateway_headers <file>: writes the sign-in headers for the gateway into <file> (mode 600), for
# curl -H @<file>, so no secret appears on a command line (where ps would show it).
#   With Cloudflare Access on: an Access service token, from ~/.fedfleet-access-client-id and
#   ~/.fedfleet-access-client-secret (Zero Trust > Access > Service credentials).
#   Before Access, or as well during the switch-over: the shared token, $TOKEN_FILE.
gateway_headers() {
  local out="$1" id="${ACCESS_ID_FILE:-$HOME/.fedfleet-access-client-id}"
  local secret="${ACCESS_SECRET_FILE:-$HOME/.fedfleet-access-client-secret}"
  local token="${TOKEN_FILE:-$HOME/.fedfleet-api-token}"
  : > "$out" && chmod 600 "$out"
  if [ -f "$id" ] && [ -f "$secret" ]; then
    printf 'CF-Access-Client-Id: %s\nCF-Access-Client-Secret: %s\n' "$(tr -d '\n' < "$id")" "$(tr -d '\n' < "$secret")" >> "$out"
  fi
  if [ -f "$token" ]; then
    printf 'Authorization: Bearer %s\n' "$(tr -d '\n' < "$token")" >> "$out"
  fi
  [ -s "$out" ] || { echo "no gateway credentials: $token or the Access service token files" >&2; return 1; }
}
