locals {
  tags = {
    project     = "fedfleet"
    component   = "cluster"
    env         = "test"
    owner       = "rohaan"
    cost-center = "se315"
    managed-by  = "tofu"
  }
}

resource "azurerm_resource_group" "burst" {
  name     = "fedfleet-burst-rg" # fixed: destroy removes exactly this group's contents
  location = var.location
  tags     = local.tags
}

resource "azurerm_virtual_network" "burst" {
  name                = "fedfleet-burst-vnet"
  location            = var.location
  resource_group_name = azurerm_resource_group.burst.name
  address_space       = ["10.60.0.0/16"] # apart from k3s's 10.42/10.43 and Tailscale's 100.64/10
  tags                = local.tags
}

resource "azurerm_subnet" "burst" {
  name                 = "nodes"
  resource_group_name  = azurerm_resource_group.burst.name
  virtual_network_name = azurerm_virtual_network.burst.name
  address_prefixes     = ["10.60.1.0/24"]
  # Private subnet: no implicit outbound path. The provider otherwise sets this to true (seen in the
  # first run's plan); outbound then goes only through the explicit public IP below.
  default_outbound_access_enabled = false
}

# No inbound rule at all: Azure's defaults then deny everything from the internet. The node is
# reached only over Tailscale, which it dials out to.
resource "azurerm_network_security_group" "burst" {
  name                = "fedfleet-burst-nsg"
  location            = var.location
  resource_group_name = azurerm_resource_group.burst.name
  tags                = local.tags
}

resource "azurerm_subnet_network_security_group_association" "burst" {
  subnet_id                 = azurerm_subnet.burst.id
  network_security_group_id = azurerm_network_security_group.burst.id
}

# Explicit outbound access: new virtual networks get private subnets without default outbound
# access, and first boot must reach Tailscale, get.k3s.io and GitHub. A public IP is the cheapest
# explicit method for a node that lives for an hour; the NSG above keeps it closed to inbound.
resource "azurerm_public_ip" "burst" {
  count               = var.nodes
  name                = "fedfleet-burst-${count.index + 1}-ip"
  location            = var.location
  resource_group_name = azurerm_resource_group.burst.name
  allocation_method   = "Static"
  sku                 = "Standard"
  tags                = local.tags
}

resource "azurerm_network_interface" "burst" {
  count               = var.nodes
  name                = "fedfleet-burst-${count.index + 1}-nic"
  location            = var.location
  resource_group_name = azurerm_resource_group.burst.name
  tags                = local.tags

  ip_configuration {
    name                          = "primary"
    subnet_id                     = azurerm_subnet.burst.id
    private_ip_address_allocation = "Dynamic"
    public_ip_address_id          = azurerm_public_ip.burst[count.index].id
  }
}

resource "azurerm_linux_virtual_machine" "burst" {
  count                           = var.nodes
  name                            = "fedfleet-burst-${count.index + 1}"
  location                        = var.location
  resource_group_name             = azurerm_resource_group.burst.name
  size                            = var.size
  admin_username                  = "ubuntu"
  disable_password_authentication = true
  network_interface_ids           = [azurerm_network_interface.burst[count.index].id]
  tags                            = merge(local.tags, { fedfleet-role = "burst" })

  admin_ssh_key {
    username   = "ubuntu"
    public_key = file(pathexpand(var.ssh_public_key))
  }

  os_disk {
    caching              = "ReadWrite"
    storage_account_type = "Standard_LRS"
    disk_size_gb         = 30
  }

  source_image_reference {
    publisher = "Canonical"
    offer     = "ubuntu-24_04-lts"
    sku       = "server"
    version   = "latest"
  }

  custom_data = base64encode(templatefile("${path.module}/first-boot.sh.tftpl", {
    hostname       = "fedfleet-burst-${count.index + 1}"
    ts_auth_key    = var.ts_auth_key
    k3s_join_token = var.k3s_join_token
    server_ip      = var.server_ip
    k3s_version    = var.k3s_version
  }))
}
