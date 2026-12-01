# Defaults here are the production sizes. Values that differ per account go in
# terraform.tfvars (copy terraform.tfvars.example). No secrets in tfvars.

variable "region" {
  description = "Huawei Cloud region. me-east-1 is ME-Riyadh."
  type        = string
  default     = "me-east-1"
}

variable "project" {
  type    = string
  default = "p3dai"
}

variable "environment" {
  type    = string
  default = "production"
}

variable "az_count" {
  description = "How many AZs to use (VMs, ELB). The region has three."
  type        = number
  default     = 2
}

variable "vpc_cidr" {
  type    = string
  default = "10.20.0.0/16"
}

variable "admin_cidrs" {
  description = "CIDRs allowed to SSH to the VMs (VPN or office range)."
  type        = list(string)
}

variable "nat_spec" {
  type    = string
  default = "1"
}

variable "nat_bandwidth_mbps" {
  type    = number
  default = 50
}

# ---------------------------------------------------------------- compute

variable "app_count" {
  type    = number
  default = 2
}

variable "worker_count" {
  type    = number
  default = 1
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

variable "app_flavor_id" {
  description = "Pin an exact ECS flavor (recommended once chosen). Null = size lookup."
  type        = string
  default     = null
}

variable "worker_flavor_id" {
  type    = string
  default = null
}

variable "image_name_regex" {
  type    = string
  default = "^Ubuntu 24\.04 server 64bit$"
}

variable "key_pair" {
  description = "Existing KPS key pair name for SSH."
  type        = string
}

variable "agency_name" {
  description = "Optional IAM agency for the VMs."
  type        = string
  default     = null
}

# ---------------------------------------------------------------- database

variable "db_ha" {
  description = "Primary/standby across two AZs."
  type        = bool
  default     = true
}

variable "db_vcpus" {
  type    = number
  default = 4
}

variable "db_memory_gb" {
  type    = number
  default = 16
}

variable "db_flavor" {
  description = "Pin an exact RDS flavor name. Null = size lookup."
  type        = string
  default     = null
}

variable "db_volume_size_gb" {
  type    = number
  default = 200
}

variable "db_backup_keep_days" {
  type    = number
  default = 14
}

variable "db_root_password" {
  description = "Optional; set only via TF_VAR_db_root_password. Null = set it in the console after create."
  type        = string
  default     = null
  sensitive   = true
}

# ---------------------------------------------------------------- storage, registry

variable "bucket_prefix" {
  description = "Globally unique prefix for OBS bucket names (lowercase)."
  type        = string
}

variable "swr_organization" {
  description = "SWR organization name."
  type        = string
}

# ---------------------------------------------------------------- edge

variable "app_domain" {
  description = "App host name, for example app.example.sa."
  type        = string
}

variable "dns_zone_id" {
  description = "Huawei DNS public zone id for the domain. Null = manage the record elsewhere."
  type        = string
  default     = null
}

variable "elb_certificate_id" {
  description = "Id of the certificate uploaded to ELB (manual step)."
  type        = string
}

variable "elb_l7_flavor_id" {
  type    = string
  default = null
}

variable "elb_bandwidth_mbps" {
  type    = number
  default = 100
}

variable "enable_waf" {
  type    = bool
  default = true
}

variable "waf_ecs_flavor" {
  description = "ECS flavor id for the WAF engine (required when enable_waf is true)."
  type        = string
  default     = null
}
