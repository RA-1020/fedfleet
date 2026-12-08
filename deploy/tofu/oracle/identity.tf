# Run Command break-glass access (deploy/oracle/break-glass/), made in the console on
# 7 Dec 2026 and imported on 8 Dec from `tofu plan -generate-config-out`, cleaned for a public
# repository in the same way as resources.tf: identifiers from var.ids, Oracle's own
# defined_tags (CreatedBy holds an e-mail address) not described. With the public SSH rule
# gone, this pair is the way into the aggregator when the tailnet is down: the instance itself
# may run commands sent through the Oracle console, and nothing else may.

# Matches exactly one instance: the aggregator.
resource "oci_identity_dynamic_group" "runcommand" {
  compartment_id = var.ids.tenancy
  name           = "fedfleet-agg-runcommand"
  description    = "Run command on fedfleet-agg only"
  matching_rule  = "instance.id = '${var.ids.instance}'"
  freeform_tags  = {}
  lifecycle {
    prevent_destroy = true
    ignore_changes  = [defined_tags]
  }
}

# Lets that instance fetch and run commands addressed to itself. On the instance the commands
# run as the unprivileged user ocarun, whose sudo is limited to six recovery commands
# (deploy/oracle/break-glass/fedfleet-ocarun).
resource "oci_identity_policy" "runcommand" {
  compartment_id = var.ids.tenancy
  name           = "fedfleet-agg-runcommand"
  description    = "Run command on fedfleet-agg only"
  statements = [
    "Allow dynamic-group 'Default'/'${oci_identity_dynamic_group.runcommand.name}' to use instance-agent-command-execution-family in tenancy where request.instance.id = target.instance.id",
  ]
  freeform_tags = {}
  lifecycle {
    prevent_destroy = true
    ignore_changes  = [defined_tags]
  }
}
