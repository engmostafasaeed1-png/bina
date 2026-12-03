# OCI Vault, one master encryption key, and the install's secrets as named placeholders.
#
# Secret values are NEVER set here. Each secret is created with the fixed text
# "PLACEHOLDER-set-outside-terraform"; the operator then adds the real value as a new secret
# version in the console (or `oci vault secret update-base64`). ignore_changes on the content
# stops Terraform from reverting it, and state only ever holds the placeholder.
#
# The env files (app, worker, migrate) are stored whole, one secret each, as on Huawei CSMS.
# node.env is per VM and not secret: scripts/oci-fetch-env.sh writes it from the instance
# metadata instead.

resource "oci_kms_vault" "this" {
  compartment_id = var.compartment_id
  display_name   = "${var.name_prefix}-vault"
  vault_type     = "DEFAULT"
  freeform_tags  = var.tags
}

resource "oci_kms_key" "this" {
  compartment_id      = var.compartment_id
  display_name        = "${var.name_prefix}-key"
  management_endpoint = oci_kms_vault.this.management_endpoint
  protection_mode     = var.key_protection_mode
  freeform_tags       = var.tags

  key_shape {
    algorithm = "AES"
    length    = 32
  }

  lifecycle {
    prevent_destroy = true
  }
}

resource "oci_vault_secret" "this" {
  for_each = toset(var.secret_names)

  compartment_id = var.compartment_id
  vault_id       = oci_kms_vault.this.id
  key_id         = oci_kms_key.this.id
  secret_name    = "${var.name_prefix}-${each.value}"
  description    = "Project 3D AI ${each.value}. Value managed outside Terraform."
  freeform_tags  = var.tags

  secret_content {
    content_type = "BASE64"
    content      = base64encode("PLACEHOLDER-set-outside-terraform")
    name         = "placeholder"
  }

  lifecycle {
    ignore_changes = [secret_content]
  }
}
