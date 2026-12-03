# Each block adopts one existing resource into the state; `tofu plan -generate-config-out` writes
# the matching resource blocks the first time (README.md). Import blocks change nothing in Oracle.
import {
  to = oci_core_instance.agg
  id = var.ids.instance
}
import {
  to = oci_core_boot_volume.agg
  id = var.ids.boot_volume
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
