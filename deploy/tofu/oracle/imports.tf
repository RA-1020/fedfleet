# Each block adopts one existing resource into the state; `tofu plan -generate-config-out` writes
# the matching resource blocks the first time (README.md). Import blocks change nothing in Oracle.
# The boot volume is not imported on its own: the provider's boot-volume resource requires a
# source_details block that a volume made with its instance does not have; its size and
# performance are part of the instance's source_details below.
import {
  to = oci_core_instance.agg
  id = var.ids.instance
}
import {
  to = oci_core_vcn.main
  id = var.ids.vcn
}
import {
  to = oci_core_subnet.public
  id = var.ids.subnet_public
}
import {
  to = oci_core_subnet.private
  id = var.ids.subnet_private
}
import {
  to = oci_core_security_list.default
  id = var.ids.security_list_default
}
import {
  to = oci_core_security_list.private
  id = var.ids.security_list_private
}
import {
  to = oci_core_route_table.default
  id = var.ids.route_table_default
}
import {
  to = oci_core_route_table.private
  id = var.ids.route_table_private
}
import {
  to = oci_core_internet_gateway.main
  id = var.ids.internet_gateway
}
import {
  to = oci_core_nat_gateway.main
  id = var.ids.nat_gateway
}
import {
  to = oci_core_service_gateway.main
  id = var.ids.service_gateway
}

# Run Command break-glass (deploy/oracle/break-glass/, identity.tf): the dynamic group that matches the
# aggregator and the policy that lets it run commands. Made in the console on 7 Dec 2026;
# adopted here so the access path is described in code like the rest.
import {
  to = oci_identity_dynamic_group.runcommand
  id = var.ids.runcommand_dg
}
import {
  to = oci_identity_policy.runcommand
  id = var.ids.runcommand_policy
}
