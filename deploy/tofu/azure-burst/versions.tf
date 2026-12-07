# Task 2.2: a burst node on Azure that joins the k3s cluster by itself at first boot.
# Unlike deploy/tofu/oracle (import only), this module CREATES everything it describes, in its own
# resource group, so `tofu destroy` removes all of it and nothing else. See README.md.
terraform {
  required_version = ">= 1.8.0"
  required_providers {
    azurerm = {
      source  = "hashicorp/azurerm"
      version = "~> 4.0"
    }
  }
}

provider "azurerm" {
  features {}
  subscription_id                 = var.subscription_id # az account show --query id -o tsv
  resource_provider_registrations = "none"              # Azure for Students: register nothing new
}
