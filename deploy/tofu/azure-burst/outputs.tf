output "nodes" {
  description = "Burst nodes: the k3s node name equals the VM name (the hostname set at first boot)."
  value       = azurerm_linux_virtual_machine.burst[*].name
}
