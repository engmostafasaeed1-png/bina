variable "name_prefix" {
  type = string
}

variable "secret_names" {
  description = "Secret names (without prefix) to create as placeholders."
  type        = list(string)
  default = [
    "bina-secrets-key",
    "bina-submission-rate-key",
    "db-root-password",
    "db-owner-password",
    "db-app-password",
    "db-submission-password",
    "keycloak-db-password",
    "keycloak-admin-password",
    "keycloak-client-secret",
    "obs-access-key-id",
    "obs-secret-access-key",
    "smtp-password",
  ]
}

variable "kms_key_id" {
  description = "KMS key that encrypts the secrets. Null = the CSMS default key."
  type        = string
  default     = null
}
