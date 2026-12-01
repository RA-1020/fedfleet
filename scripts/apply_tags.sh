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

component() {   # $1 = type (Azure returns some in lower case), $2 = name
  case "$(printf '%s' "$1" | tr '[:upper:]' '[:lower:]')" in
    microsoft.compute/virtualmachines|microsoft.compute/disks)
      case "$2" in *standby*) echo standby ;; *) echo site ;; esac ;;
    microsoft.network/*) echo network ;;
    # fedfleetruns* holds the run backups; any other account was made for the Function app
    microsoft.storage/storageaccounts) case "$2" in fedfleetruns*) echo backup ;; *) echo report ;; esac ;;
    microsoft.web/sites|microsoft.web/serverfarms) echo report ;;
    microsoft.insights/*|microsoft.operationalinsights/*) echo report ;;
    microsoft.managedidentity/*) echo report ;;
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
