# Defaults are the starting sizes for one customer's production install. Values that differ per
# customer go in terraform.tfvars (copy terraform.tfvars.example). No secrets in tfvars.

# ---------------------------------------------------------------- tenancy

variable "tenancy_ocid" {
  description = "The customer's tenancy OCID."
  type        = string
}

variable "compartment_ocid" {
  description = "The compartment the customer created for this install (everything goes in it)."
  type        = string
}

variable "region" {
  description = "OCI region identifier. me-riyadh-1 (Riyadh) by default; me-jeddah-1 (Jeddah) is the other Saudi region."
  type        = string
  default     = "me-riyadh-1"
}

variable "oci_config_profile" {
  description = "Profile in ~/.oci/config with the Terraform user's API key."
  type        = string
  default     = "DEFAULT"
}

variable "project" {
  type    = string
  default = "p3dai"
}

variable "install_name" {
  description = "Short name of this install, for example the customer: lower case letters and digits."
  type        = string

  validation {
    condition     = can(regex("^[a-z][a-z0-9]{1,15}$", var.install_name))
    error_message = "install_name: 2 to 16 lower-case letters and digits, starting with a letter."
  }
}

# ---------------------------------------------------------------- network

variable "vcn_cidr" {
  type    = string
  default = "10.40.0.0/16"
}

variable "lb_ingress_cidrs" {
  description = "Who may reach the load balancer (0.0.0.0/0 = public)."
  type        = list(string)
  default     = ["0.0.0.0/0"]
}

variable "bastion_client_cidrs" {
  description = "Public ranges allowed to open OCI Bastion sessions (operators)."
  type        = list(string)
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

variable "vm_shape" {
  type    = string
  default = "VM.Standard.E5.Flex"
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

variable "image_id" {
  description = "Pin the Ubuntu 22.04 image OCID once chosen. Null = newest platform image."
  type        = string
  default     = null
}

variable "ssh_public_key" {
  description = "One OpenSSH public key (one line) for the operators. Public key only."
  type        = string
}

# ---------------------------------------------------------------- database

variable "db_shape" {
  type    = string
  default = "PostgreSQL.VM.Standard.E5.Flex"
}

variable "db_ocpus" {
  type    = number
  default = 2
}

variable "db_memory_gb" {
  type    = number
  default = 32
}

variable "db_instance_count" {
  description = "1 = single node; 2 = primary plus a standby node (production)."
  type        = number
  default     = 2
}

variable "db_config_id" {
  description = "Optional custom PostgreSQL configuration OCID (for example to allow the vector extension)."
  type        = string
  default     = null
}

variable "db_backup_retention_days" {
  type    = number
  default = 14
}

variable "db_admin_username" {
  type    = string
  default = "manara_admin"
}

variable "db_admin_password_from_vault" {
  description = "Read the DB admin password from the vault secret <prefix>-db-admin-password (keeps it out of state). Set its value before the database is created."
  type        = bool
  default     = true
}

variable "db_admin_password_secret_version" {
  description = "Version of the db-admin-password secret that holds the real value (version 1 is the placeholder)."
  type        = string
  default     = "2"
}

variable "db_admin_password" {
  description = "Fallback when db_admin_password_from_vault = false: TF_VAR_db_admin_password only (stored in state)."
  type        = string
  default     = null
  sensitive   = true
}

# ---------------------------------------------------------------- storage, registry, vault

variable "bucket_name" {
  description = "Object Storage bucket name. Null = <project>-<install_name>-files."
  type        = string
  default     = null
}

variable "bucket_encrypt_with_vault_key" {
  description = "Encrypt the bucket with the install's vault key instead of an Oracle-managed key."
  type        = bool
  default     = false
}

variable "bucket_noncurrent_version_days" {
  type    = number
  default = 90
}

variable "ocir_repo_prefix" {
  description = "Path prefix of the OCIR repositories inside the namespace (empty = none)."
  type        = string
  default     = "project3dai"
}

variable "vault_key_protection_mode" {
  type    = string
  default = "HSM"
}

# ---------------------------------------------------------------- identity

variable "create_dynamic_group" {
  description = "false (default): the customer's admin creates the dynamic group (output dynamic_group_matching_rule). true: Terraform creates it, which needs manage dynamic-groups in tenancy."
  type        = bool
  default     = false
}

variable "dynamic_group_name" {
  description = "Dynamic group name. Null = <project>-<install_name>-vms."
  type        = string
  default     = null
}

# ---------------------------------------------------------------- edge

variable "app_domain" {
  description = "App host name, for example app.customer.sa (the A record points at lb_public_ip)."
  type        = string
}

variable "certificate_ocid" {
  description = "Certificate in OCI Certificates for app_domain (imported in the console). Recommended."
  type        = string
  default     = null
}

variable "lb_certificate_name" {
  description = "Or: name of a certificate uploaded to the load balancer by hand."
  type        = string
  default     = null
}

variable "lb_min_bandwidth_mbps" {
  type    = number
  default = 10
}

variable "lb_max_bandwidth_mbps" {
  type    = number
  default = 100
}

variable "enable_waf" {
  type    = bool
  default = true
}

variable "waf_block" {
  description = "false = detect only (first week), true = block."
  type        = bool
  default     = false
}
