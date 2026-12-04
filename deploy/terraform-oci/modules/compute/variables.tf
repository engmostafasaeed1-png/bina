variable "tenancy_id" {
  description = "Tenancy OCID (availability domains are listed at the tenancy)."
  type        = string
}

variable "compartment_id" {
  type = string
}

variable "name_prefix" {
  type = string
}

variable "subnet_id" {
  description = "OCID of the private app subnet."
  type        = string
}

variable "app_nsg_id" {
  type = string
}

variable "worker_nsg_id" {
  type = string
}

variable "app_count" {
  description = "Number of app VMs (Caddy, frontend, api, Keycloak)."
  type        = number
  default     = 2
}

variable "worker_count" {
  description = "Number of worker VMs."
  type        = number
  default     = 1
}

variable "shape" {
  description = "Flex VM shape. Check which shapes the region and the tenancy's limits offer."
  type        = string
  default     = "VM.Standard.E5.Flex"
}

variable "app_ocpus" {
  type    = number
  default = 2
}

variable "app_memory_gb" {
  type    = number
  default = 16
}

variable "worker_ocpus" {
  type    = number
  default = 2
}

variable "worker_memory_gb" {
  type    = number
  default = 16
}

variable "image_operating_system" {
  description = "Platform image operating system name used for the lookup."
  type        = string
  default     = "Canonical Ubuntu"
}

variable "image_operating_system_version" {
  type    = string
  default = "22.04"
}

variable "image_id" {
  description = "Pin an exact image OCID (recommended once chosen). Null = newest image of the lookup."
  type        = string
  default     = null
}

variable "boot_volume_size_gb" {
  description = "Boot volume size in GB (Docker images and logs live here)."
  type        = number
  default     = 100
}

variable "ssh_public_key" {
  description = "One OpenSSH public key (one line) for the default user and the manara deploy user. Public key only."
  type        = string
}

variable "app_dir" {
  description = "Directory created on every VM for the run kit."
  type        = string
  default     = "/opt/manara"
}

variable "tags" {
  type    = map(string)
  default = {}
}
