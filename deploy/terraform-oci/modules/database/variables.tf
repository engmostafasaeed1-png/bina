variable "compartment_id" {
  type = string
}

variable "name_prefix" {
  type = string
}

variable "subnet_id" {
  description = "OCID of the private data subnet."
  type        = string
}

variable "nsg_id" {
  description = "NSG that admits 5432 from the app and worker NSGs only."
  type        = string
}

variable "postgres_version" {
  type    = string
  default = "16"
}

variable "shape" {
  description = "OCI Database with PostgreSQL shape name. Check the shapes offered in the region (console: create DB system, or `oci psql shape-summary list-shapes`)."
  type        = string
  default     = "PostgreSQL.VM.Standard.E5.Flex"
}

variable "ocpus" {
  type    = number
  default = 2
}

variable "memory_gb" {
  type    = number
  default = 32
}

variable "instance_count" {
  description = "Database nodes: 1 = primary only; 2 or more = primary plus standby/read nodes for failover. Production: 2."
  type        = number
  default     = 2

  validation {
    condition     = var.instance_count >= 1
    error_message = "instance_count must be at least 1."
  }
}

variable "config_id" {
  description = "Optional custom configuration OCID (for example one that allows the vector extension). Null = the service default."
  type        = string
  default     = null
}

variable "storage_regionally_durable" {
  description = "Regionally durable storage (across ADs where the region has several). Set false only in a single-AD layout that requires an AD."
  type        = bool
  default     = true
}

variable "availability_domain" {
  description = "AD for AD-local storage, used only when storage_regionally_durable is false."
  type        = string
  default     = null
}

variable "admin_username" {
  description = "Name of the DB system's admin user (not a superuser). Check the service's reserved names."
  type        = string
  default     = "manara_admin"
}

variable "admin_password_secret_id" {
  description = "OCID of the Vault secret that holds the admin password (recommended: keeps it out of state)."
  type        = string
  default     = null
}

variable "admin_password_secret_version" {
  description = "Version number of that secret to use (the first real value is usually version 2, after the placeholder)."
  type        = string
  default     = "2"
}

variable "admin_password" {
  description = "Fallback only: plain-text admin password via TF_VAR_db_admin_password (stored in state)."
  type        = string
  default     = null
  sensitive   = true
}

variable "maintenance_window_start" {
  description = "Weekly maintenance window start, \"DDD HH:MM\" in UTC. SUN 23:00 UTC is Monday 02:00 Riyadh."
  type        = string
  default     = "SUN 23:00"
}

variable "backup_start" {
  description = "Daily backup start, HH:MM in UTC. 23:00 UTC is 02:00 Riyadh."
  type        = string
  default     = "23:00"
}

variable "backup_retention_days" {
  description = "Days the automatic backups are kept."
  type        = number
  default     = 14
}

variable "tags" {
  type    = map(string)
  default = {}
}
