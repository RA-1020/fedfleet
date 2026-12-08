variable "oci_profile" {
  description = "Profile in ~/.oci/config holding the read-only fedfleet-tofu key"
  type        = string
  default     = "FEDFLEET"
}

variable "region" {
  description = "Hashim's tenancy has one region, its home region"
  type        = string
  default     = "ap-mumbai-1"
}

# Oracle's identifiers of the existing resources. Not secret, but kept out of the public repository
# with everything else that names the live system: they live in ids.auto.tfvars (git-ignored),
# made from ids.auto.tfvars.example.
variable "ids" {
  description = "OCIDs of the resources to import"
  type = object({
    tenancy               = string
    instance              = string
    image                 = string
    vcn                   = string
    dhcp_options          = string
    subnet_public         = string
    subnet_private        = string
    security_list_default = string
    security_list_private = string
    route_table_default   = string
    route_table_private   = string
    internet_gateway      = string
    nat_gateway           = string
    nat_public_ip         = string
    service_gateway       = string
    oracle_services       = string
    runcommand_dg         = string
    runcommand_policy     = string
  })
}
