variable "name_prefix" {
  type = string
}

variable "availability_zones" {
  description = "AZs to spread the VMs over. App VM i goes to availability_zones[i % length]."
  type        = list(string)
}

variable "subnet_id" {
  description = "Subnet id (network id) of the app subnet."
  type        = string
}

variable "app_security_group_id" {
  type = string
}

variable "worker_security_group_id" {
  type = string
}

variable "app_count" {
  description = "Number of app VMs (Caddy, frontend, api, Keycloak)."
  type        = number
  default     = 2
}

variable "worker_count" {
  description = "Number of worker VMs. 0 runs the worker on the app VM (staging)."
  type        = number
  default     = 1
}

variable "app_vcpus" {
  type    = number
  default = 4
}

variable "app_memory_gb" {
  type    = number
  default = 8
}

variable "worker_vcpus" {
  type    = number
  default = 4
}

variable "worker_memory_gb" {
  type    = number
  default = 8
}

variable "flavor_performance_type" {
  description = "ECS flavor family used for the lookup (\"normal\" = general purpose)."
  type        = string
  default     = "normal"
}

variable "app_flavor_id" {
  description = "Pin an exact ECS flavor for app VMs (for example \"c7.xlarge.2\"). Null = first match of the size lookup."
  type        = string
  default     = null
}

variable "worker_flavor_id" {
  description = "Pin an exact ECS flavor for worker VMs. Null = first match of the size lookup."
  type        = string
  default     = null
}

variable "image_name_regex" {
  description = "Regex for the public Ubuntu LTS image name. Check the names in the Riyadh image list (IMS > Public Images) and adjust."
  type        = string
  default     = "^Ubuntu 24\\.04 server 64bit$"
}

variable "system_disk_type" {
  description = "EVS type of the system disk (SAS, SSD, GPSSD, ESSD; availability differs per AZ)."
  type        = string
  default     = "GPSSD"
}

variable "system_disk_size" {
  description = "System disk size in GB (Docker images and logs live here)."
  type        = number
  default     = 100
}

variable "key_pair" {
  description = "Name of an existing KPS key pair for SSH. Create it in the console; the private key never enters Terraform."
  type        = string
}

variable "agency_name" {
  description = "Optional IAM agency attached to the VMs (for example to read CSMS secrets or pull from SWR without static keys). Null = none."
  type        = string
  default     = null
}

variable "app_dir" {
  description = "Directory created on every VM for the run kit."
  type        = string
  default     = "/opt/project3dai"
}

variable "tags" {
  type    = map(string)
  default = {}
}
