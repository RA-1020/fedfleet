# Task 2.1: the Oracle aggregator's infrastructure, described in OpenTofu by IMPORT only.
# Nothing here was created by Tofu, and nothing is meant to be: the API key it uses (user
# fedfleet-tofu, group fedfleet-tofu) may only read, so even a mistaken `tofu apply` that tried
# to change a resource would be refused by Oracle. See README.md.
terraform {
  required_version = ">= 1.8.0"
  required_providers {
    oci = {
      source  = "oracle/oci"
      version = ">= 6.0.0"
    }
  }
}

provider "oci" {
  config_file_profile = var.oci_profile   # ~/.oci/config on the operator's Mac; the key stays there
  region              = var.region
}
