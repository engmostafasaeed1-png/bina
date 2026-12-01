variable "name_prefix" {
  type = string
}

variable "vpc_id" {
  type = string
}

variable "subnet_id" {
  description = "Subnet id (network id) of the data subnet."
  type        = string
}

variable "security_group_id" {
  type = string
}

variable "availability_zones" {
  description = "One AZ = single instance (staging). Two AZs = primary in [0], standby in [1] (production)."
  type        = list(string)

  validation {
    condition     = length(var.availability_zones) == 1 || length(var.availability_zones) == 2
    error_message = "Give one AZ (single) or two AZs (primary/standby)."
  }
}

variable "postgres_version" {
  type    = string
  default = "16"
}

variable "vcpus" {
  type    = number
  default = 4
}

variable "memory_gb" {
  type    = number
  default = 16
}

variable "flavor" {
  description = "Pin an exact RDS flavor name (the HA flavor ends in .ha). Null = first match of the size lookup."
  type        = string
  default     = null
}

variable "volume_type" {
  description = "RDS storage type: CLOUDSSD, ESSD, ULTRAHIGH or LOCALSSD (case-sensitive; availability differs per region)."
  type        = string
  default     = "CLOUDSSD"
}

variable "volume_size_gb" {
  type    = number
  default = 100
}

variable "ha_replication_mode" {
  description = "Primary/standby replication: \"async\" (lower write latency) or \"sync\" (no committed-data loss on failover)."
  type        = string
  default     = "async"
}

variable "backup_keep_days" {
  description = "Days of automated backups and point-in-time recovery."
  type        = number
  default     = 14
}

variable "backup_start_time" {
  description = "Daily backup window in UTC, hh:mm-hh:mm with a one-hour span. 23:00-00:00 UTC is 02:00-03:00 Riyadh."
  type        = string
  default     = "23:00-00:00"
}

variable "root_password" {
  description = <<-EOT
    Password of the RDS root user. Leave null to create the instance without one
    and reset it in the console afterwards (keeps it out of state). If set, pass it
    as TF_VAR_db_root_password, never in a tfvars file; it is then stored in state.
  EOT
  type        = string
  default     = null
  sensitive   = true
}

variable "tags" {
  type    = map(string)
  default = {}
}
