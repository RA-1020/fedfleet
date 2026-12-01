#!/usr/bin/env bash
# Apply the tagging standard (docs/TAGGING.md, task 10.8) to every resource in the Azure resource
# group, merged with any tags already there. Run from the Mac after `az login`.
#
#   scripts/apply_tags.sh            show what would be tagged (no change)
#   scripts/apply_tags.sh --apply    tag them
#
# The component is chosen from the resource type; anything unrecognised gets component=storage only
# if it is a disk or account, otherwise it is listed and skipped, so nothing is tagged wrongly.
set -uo pipefail
RG="${AZ_RESOURCE_GROUP:-fedfleet-rg}"
APPLY=0; [ "${1:-}" = "--apply" ] && APPLY=1

component() {   # $1 = type, $2 = name
  case "$1" in
    Microsoft.Compute/virtualMachines) case "$2" in *standby*) echo standby ;; *) echo site ;; esac ;;
    Microsoft.Compute/disks) case "$2" in *standby*) echo standby ;; *) echo site ;; esac ;;
    Microsoft.Network/*) echo network ;;
    Microsoft.Storage/storageAccounts) echo backup ;;
    Microsoft.Web/sites|Microsoft.Web/serverFarms) echo report ;;
    Microsoft.Insights/*|Microsoft.OperationalInsights/*) echo report ;;
    Microsoft.ManagedIdentity/*) echo report ;;
    *) echo "" ;;
  esac
}

az resource list -g "$RG" --query "[].[id, type, name]" -o tsv | while IFS=$'\t' read -r id type name; do
  comp=$(component "$type" "$name")
  if [ -z "$comp" ]; then
    echo "skip   $type  $name  (no component rule; tag it by hand)"
    continue
  fi
  echo "tag    $type  $name  component=$comp"
  if [ "$APPLY" -eq 1 ]; then
    az tag update --resource-id "$id" --operation Merge --output none --tags \
      project=fedfleet component="$comp" env=live owner=rohaan cost-center=se315 managed-by=manual \
      || echo "!! failed: $name"
  fi
done
[ "$APPLY" -eq 1 ] || echo "(dry run; add --apply to tag)"
