variable "compartment_id" {
  type = string
}

variable "name_prefix" {
  type = string
}

variable "key_protection_mode" {
  description = "HSM (key material never leaves the HSM) or SOFTWARE."
  type        = string
  default     = "HSM"

  validation {
    condition     = contains(["HSM", "SOFTWARE"], var.key_protection_mode)
    error_message = "key_protection_mode must be HSM or SOFTWARE."
  }
}

variable "secret_names" {
  description = "Secret names (without the prefix) to create as placeholders."
  type        = list(string)
  default = [
    # Whole env files, written to /etc/manara by scripts/oci-fetch-env.sh.
    "app-env",
    "worker-env",
    "migrate-env",
    # The DB system's admin password (the database module reads it from here).
    "db-admin-password",
    # OCIR auth token of the pull-only user, for `oci-fetch-env.sh --docker-login`.
    "ocir-pull-token",
    # Keycloak master-realm admin, for `python -m app.licensing install` (KEYCLOAK_ADMIN_PASSWORD).
    "keycloak-admin-password",
  ]
}

variable "tags" {
  type    = map(string)
  default = {}
}
