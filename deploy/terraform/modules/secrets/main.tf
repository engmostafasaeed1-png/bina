# CSMS secrets created as named placeholders. Real values are set outside
# Terraform (console or KooCLI / CSMS API, creating a new secret version), never in this repo.
#
# Trade-off: the provider requires secret_text or secret_binary on create, so
# every secret starts with a fixed placeholder string. ignore_changes stops
# Terraform from reverting the real value. The provider stores only a hash of
# secret_text in state, and that hash is of the placeholder, so no real value
# reaches state through this module.

resource "huaweicloud_csms_secret" "this" {
  for_each = toset(var.secret_names)

  name        = "${var.name_prefix}-${each.value}"
  description = "Project 3D AI ${each.value}. Value managed outside Terraform."
  secret_text = "PLACEHOLDER-set-outside-terraform"
  kms_key_id  = var.kms_key_id

  lifecycle {
    ignore_changes = [secret_text]
  }
}
