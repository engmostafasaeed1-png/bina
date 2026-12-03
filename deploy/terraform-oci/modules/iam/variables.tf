variable "tenancy_id" {
  description = "Tenancy OCID (dynamic groups live at the tenancy)."
  type        = string
}

variable "compartment_id" {
  type = string
}

variable "region" {
  description = "Region identifier, for the Object Storage service principal name."
  type        = string
}

variable "name_prefix" {
  type = string
}

variable "instance_ids" {
  description = "OCIDs of every VM of this install."
  type        = list(string)
}

variable "vault_id" {
  description = "The install's vault: the VMs may read its secrets and no others."
  type        = string
}

variable "db_admin_secret_id" {
  description = "Secret holding the DB admin password, readable by the PostgreSQL service. Null = no statement."
  type        = string
  default     = null
}

variable "objectstorage_key_id" {
  description = "Vault key Object Storage may use for the bucket. Null = no statement."
  type        = string
  default     = null
}

variable "tags" {
  type    = map(string)
  default = {}
}
