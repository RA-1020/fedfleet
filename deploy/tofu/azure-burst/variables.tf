variable "subscription_id" {
  description = "Azure subscription (az account show --query id -o tsv); in burst.auto.tfvars, local only."
  type        = string
}

variable "location" {
  description = "Azure region; site 2's region, which the Students subscription allows."
  type        = string
  default     = "indiasouthcentral"
}

variable "nodes" {
  description = "How many burst nodes. Each is a B2s with 2 vCPUs; check the regional quota first."
  type        = number
  default     = 1
  validation {
    condition     = var.nodes >= 0 && var.nodes <= 2
    error_message = "nodes must be 0, 1 or 2 (Students quota)."
  }
}

variable "size" {
  description = "VM size. x86 B2s: Azure refused the Arm B2ps_v2 in this region in the 2.9 drill."
  type        = string
  default     = "Standard_B2s"
}

variable "ssh_public_key" {
  description = "Public key Azure requires for the admin user; logins go through Tailscale SSH anyway."
  type        = string
  default     = "~/.ssh/fedfleet_ed25519.pub"
}

variable "server_ip" {
  description = "Tailscale address of the k3s server (the aggregator)."
  type        = string
  default     = "100.69.230.89"
}

variable "k3s_version" {
  description = "Same pin as deploy/k8s/install-server.sh and join-agent.sh."
  type        = string
  default     = "v1.37.2+k3s1"
}

# The two secrets below are single-use and expire; scripts/burst.sh passes them as TF_VAR_*
# environment variables from root-only files, so they never appear on screen or in git.
# They do end up in the local state file (custom data), which is gitignored and stays on the Mac.
variable "ts_auth_key" {
  description = "Tailscale auth key: one-off, ephemeral, pre-approved, tags tag:site and tag:region-ap-indiasouthcentral."
  type        = string
  sensitive   = true
}

variable "k3s_join_token" {
  description = "k3s BOOTSTRAP token (k3s token create --ttl 30m), never the server token (decision 0003)."
  type        = string
  sensitive   = true
}
