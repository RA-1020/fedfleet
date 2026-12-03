# The aggregator's Oracle resources as they were on 3 Dec 2026, from `tofu plan
# -generate-config-out` (OpenTofu 1.x, provider oracle/oci 9.15.0), cleaned for a public
# repository: identifiers come from var.ids (git-ignored) or from references between resources.
# Three things are deliberately not described, so they can never show as a difference:
#   defined_tags   Oracle's own CreatedBy/CreatedOn tags (CreatedBy holds an e-mail address)
#   metadata       the instance's SSH public key
#   state          whether the instance is running (FedFleet starts and stops nothing in Oracle)
# Every resource has prevent_destroy; the API key can only read in any case (README.md).

resource "oci_core_vcn" "main" {
  cidr_block                       = "10.0.0.0/16"
  cidr_blocks                      = ["10.0.0.0/16"]
  compartment_id                   = var.ids.tenancy
  display_name                     = "fedfleet-vcn"
  dns_label                        = "fedfleetvcn"
  ipv6private_cidr_blocks          = []
  is_ipv6enabled                   = false
  is_oracle_gua_allocation_enabled = null
  security_attributes              = {}
  freeform_tags = {
    VCN         = "2026-10-17T17:21:17.100Z"
    component   = "network"
    cost-center = "se315"
    env         = "live"
    managed-by  = "manual"
    owner       = "rohaan"
    project     = "fedfleet"
  }
  lifecycle {
    prevent_destroy = true
    ignore_changes  = [defined_tags]
  }
}

resource "oci_core_internet_gateway" "main" {
  compartment_id = var.ids.tenancy
  display_name   = "Internet gateway-fedfleet-vcn"
  enabled        = true
  route_table_id = null
  vcn_id         = oci_core_vcn.main.id
  freeform_tags  = { VCN = "2026-10-17T17:21:17.100Z" }
  lifecycle {
    prevent_destroy = true
    ignore_changes  = [defined_tags]
  }
}

# Made by the console's VCN wizard with the private subnet; unused by FedFleet.
resource "oci_core_nat_gateway" "main" {
  block_traffic  = false
  compartment_id = var.ids.tenancy
  display_name   = "NAT gateway-fedfleet-vcn"
  public_ip_id   = var.ids.nat_public_ip
  route_table_id = null
  vcn_id         = oci_core_vcn.main.id
  freeform_tags  = { VCN = "2026-10-17T17:21:17.100Z" }
  lifecycle {
    prevent_destroy = true
    ignore_changes  = [defined_tags]
  }
}

resource "oci_core_service_gateway" "main" {
  compartment_id = var.ids.tenancy
  display_name   = "Service gateway-fedfleet-vcn"
  route_table_id = null
  vcn_id         = oci_core_vcn.main.id
  freeform_tags  = { VCN = "2026-10-17T17:21:17.100Z" }
  services {
    service_id = var.ids.oracle_services
  }
  lifecycle {
    prevent_destroy = true
    ignore_changes  = [defined_tags]
  }
}

resource "oci_core_route_table" "default" {
  compartment_id = var.ids.tenancy
  display_name   = "default route table for fedfleet-vcn"
  vcn_id         = oci_core_vcn.main.id
  freeform_tags  = { VCN = "2026-10-17T17:21:17.100Z" }
  route_rules {
    description       = ""
    destination       = "0.0.0.0/0"
    destination_type  = "CIDR_BLOCK"
    network_entity_id = oci_core_internet_gateway.main.id
    route_type        = "STATIC"
  }
  lifecycle {
    prevent_destroy = true
    ignore_changes  = [defined_tags]
  }
}

resource "oci_core_route_table" "private" {
  compartment_id = var.ids.tenancy
  display_name   = "route table for private private subnet-fedfleet-vcn"
  vcn_id         = oci_core_vcn.main.id
  freeform_tags  = { VCN = "2026-10-17T17:21:17.100Z" }
  route_rules {
    description       = ""
    destination       = "0.0.0.0/0"
    destination_type  = "CIDR_BLOCK"
    network_entity_id = oci_core_nat_gateway.main.id
    route_type        = "STATIC"
  }
  route_rules {
    description       = ""
    destination       = "all-bom-services-in-oracle-services-network"
    destination_type  = "SERVICE_CIDR_BLOCK"
    network_entity_id = oci_core_service_gateway.main.id
    route_type        = "STATIC"
  }
  lifecycle {
    prevent_destroy = true
    ignore_changes  = [defined_tags]
  }
}

# The public subnet's security list, which applies to the aggregator. Its last ingress rule admits
# SSH (TCP 22) from anywhere: the console's default when the VCN was made. Kept here exactly as it
# is; whether to remove it is a separate decision (README.md, "Findings").
resource "oci_core_security_list" "default" {
  compartment_id = var.ids.tenancy
  display_name   = "Default Security List for fedfleet-vcn"
  vcn_id         = oci_core_vcn.main.id
  freeform_tags  = { VCN = "2026-10-17T17:21:17.100Z" }
  egress_security_rules {
    description      = ""
    destination      = "0.0.0.0/0"
    destination_type = "CIDR_BLOCK"
    protocol         = "all"
    stateless        = false
  }
  ingress_security_rules {
    description = ""
    protocol    = "1"
    source      = "10.0.0.0/16"
    source_type = "CIDR_BLOCK"
    stateless   = false
    icmp_options {
      code = -1
      type = 3
    }
  }
  ingress_security_rules {
    description = ""
    protocol    = "1"
    source      = "0.0.0.0/0"
    source_type = "CIDR_BLOCK"
    stateless   = false
    icmp_options {
      code = 4
      type = 3
    }
  }
  ingress_security_rules {
    description = ""
    protocol    = "6"
    source      = "0.0.0.0/0"
    source_type = "CIDR_BLOCK"
    stateless   = false
    tcp_options {
      max = 22
      min = 22
    }
  }
  lifecycle {
    prevent_destroy = true
    ignore_changes  = [defined_tags]
  }
}

resource "oci_core_security_list" "private" {
  compartment_id = var.ids.tenancy
  display_name   = "security list for private subnet-fedfleet-vcn"
  vcn_id         = oci_core_vcn.main.id
  freeform_tags  = { VCN = "2026-10-17T17:21:17.100Z" }
  egress_security_rules {
    description      = ""
    destination      = "0.0.0.0/0"
    destination_type = "CIDR_BLOCK"
    protocol         = "all"
    stateless        = false
  }
  ingress_security_rules {
    description = ""
    protocol    = "1"
    source      = "10.0.0.0/16"
    source_type = "CIDR_BLOCK"
    stateless   = false
    icmp_options {
      code = -1
      type = 3
    }
  }
  ingress_security_rules {
    description = ""
    protocol    = "1"
    source      = "0.0.0.0/0"
    source_type = "CIDR_BLOCK"
    stateless   = false
    icmp_options {
      code = 4
      type = 3
    }
  }
  ingress_security_rules {
    description = ""
    protocol    = "6"
    source      = "10.0.0.0/16"
    source_type = "CIDR_BLOCK"
    stateless   = false
    tcp_options {
      max = 22
      min = 22
    }
  }
  lifecycle {
    prevent_destroy = true
    ignore_changes  = [defined_tags]
  }
}

resource "oci_core_subnet" "public" {
  availability_domain        = null
  cidr_block                 = "10.0.0.0/24"
  compartment_id             = var.ids.tenancy
  dhcp_options_id            = var.ids.dhcp_options
  display_name               = "public subnet-fedfleet-vcn"
  dns_label                  = "sub10171721180"
  ipv4cidr_blocks            = ["10.0.0.0/24"]
  ipv6cidr_block             = null
  ipv6cidr_blocks            = []
  prohibit_internet_ingress  = false
  prohibit_public_ip_on_vnic = false
  route_table_id             = oci_core_route_table.default.id
  security_list_ids          = [oci_core_security_list.default.id]
  vcn_id                     = oci_core_vcn.main.id
  freeform_tags              = { VCN = "2026-10-17T17:21:17.100Z" }
  lifecycle {
    prevent_destroy = true
    ignore_changes  = [defined_tags]
  }
}

resource "oci_core_subnet" "private" {
  availability_domain        = null
  cidr_block                 = "10.0.1.0/24"
  compartment_id             = var.ids.tenancy
  dhcp_options_id            = var.ids.dhcp_options
  display_name               = "private subnet-fedfleet-vcn"
  dns_label                  = "sub10171721181"
  ipv4cidr_blocks            = ["10.0.1.0/24"]
  ipv6cidr_block             = null
  ipv6cidr_blocks            = []
  prohibit_internet_ingress  = true
  prohibit_public_ip_on_vnic = true
  route_table_id             = oci_core_route_table.private.id
  security_list_ids          = [oci_core_security_list.private.id]
  vcn_id                     = oci_core_vcn.main.id
  freeform_tags              = { VCN = "2026-10-17T17:21:17.100Z" }
  lifecycle {
    prevent_destroy = true
    ignore_changes  = [defined_tags]
  }
}

resource "oci_core_instance" "agg" {
  availability_domain = "CepG:AP-MUMBAI-1-AD-1"
  compartment_id      = var.ids.tenancy
  display_name        = "fedfleet-agg"
  extended_metadata   = {}
  fault_domain        = "FAULT-DOMAIN-3"
  security_attributes = {}
  shape               = "VM.Standard.A1.Flex"
  freeform_tags = {
    component   = "aggregator"
    cost-center = "se315"
    env         = "live"
    managed-by  = "manual"
    owner       = "rohaan"
    project     = "fedfleet"
  }
  agent_config {
    are_all_plugins_disabled = false
    is_management_disabled   = false
    is_monitoring_disabled   = false
    plugins_config {
      desired_state = "DISABLED"
      name          = "Vulnerability Scanning"
    }
    plugins_config {
      desired_state = "DISABLED"
      name          = "OS Management Hub Agent"
    }
    plugins_config {
      desired_state = "DISABLED"
      name          = "Management Agent"
    }
    plugins_config {
      desired_state = "ENABLED"
      name          = "Custom Logs Monitoring"
    }
    plugins_config {
      desired_state = "DISABLED"
      name          = "Compute RDMA GPU Monitoring"
    }
    plugins_config {
      desired_state = "ENABLED"
      name          = "Compute Instance Run Command"
    }
    plugins_config {
      desired_state = "ENABLED"
      name          = "Compute Instance Monitoring"
    }
    plugins_config {
      desired_state = "DISABLED"
      name          = "Compute HPC RDMA Auto-Configuration"
    }
    plugins_config {
      desired_state = "DISABLED"
      name          = "Compute HPC RDMA Authentication"
    }
    plugins_config {
      desired_state = "ENABLED"
      name          = "Cloud Guard Workload Protection"
    }
    plugins_config {
      desired_state = "DISABLED"
      name          = "Block Volume Management"
    }
    plugins_config {
      desired_state = "DISABLED"
      name          = "Bastion"
    }
  }
  availability_config {
    is_live_migration_preferred = false
    recovery_action             = "RESTORE_INSTANCE"
  }
  create_vnic_details {
    assign_ipv6ip             = false
    assign_private_dns_record = false
    assign_public_ip          = "true"
    display_name              = "fedfleet-vcn"
    freeform_tags             = {}
    hostname_label            = "fedfleet-vcn"
    nsg_ids                   = []
    private_ip                = "10.0.0.185"
    private_ip_id             = ""
    security_attributes       = {}
    skip_source_dest_check    = false
    subnet_cidr               = ""
    subnet_id                 = oci_core_subnet.public.id
    vlan_id                   = ""
  }
  instance_options {
    are_legacy_imds_endpoints_disabled = true
  }
  launch_options {
    boot_volume_type                    = "PARAVIRTUALIZED"
    firmware                            = "UEFI_64"
    is_consistent_volume_naming_enabled = true
    is_encryption_in_transit_enabled    = false
    is_pv_encryption_in_transit_enabled = true
    network_type                        = "PARAVIRTUALIZED"
    remote_data_volume_type             = "PARAVIRTUALIZED"
  }
  shape_config {
    baseline_ocpu_utilization = ""
    local_volume_size_in_gbs  = 0
    memory_in_gbs             = 12
    nvmes                     = 0
    ocpus                     = 2
    resource_management       = ""
    vcpus                     = 2
  }
  source_details {
    boot_volume_size_in_gbs         = "47"
    boot_volume_vpus_per_gb         = "10"
    is_preserve_boot_volume_enabled = false
    kms_key_id                      = ""
    source_id                       = var.ids.image
    source_type                     = "image"
  }
  lifecycle {
    prevent_destroy = true
    ignore_changes  = [defined_tags, metadata, create_vnic_details[0].defined_tags, state]
  }
}
