# Instance principal for this install's VMs: a dynamic group of exactly these instances, and a
# policy (attached to the install's compartment) that lets them
#   - read the secret bundles of THIS install's vault only (env files, OCIR pull token), and
#   - pull from OCIR repositories in the compartment.
# Optional statements: the DB system reads its admin password from the vault, and Object Storage
# uses the vault key to encrypt the bucket.
#
# Identity-domain tenancies: the dynamic group is created in the Default domain. Check the
# group and policy in the console after apply (Identity > Domains > Default > Dynamic groups).

locals {
  matching_rule = "ANY {${join(", ", [for id in var.instance_ids : "instance.id = '${id}'"])}}"
  dg            = oci_identity_dynamic_group.vms.name

  base_statements = [
    "Allow dynamic-group ${local.dg} to read secret-bundles in compartment id ${var.compartment_id} where target.vault.id = '${var.vault_id}'",
    "Allow dynamic-group ${local.dg} to read repos in compartment id ${var.compartment_id}",
  ]

  db_secret_statements = var.db_admin_secret_id == null ? [] : [
    "Allow any-user to read secret-bundles in compartment id ${var.compartment_id} where ALL {request.principal.type = 'postgresqldbsystem', target.secret.id = '${var.db_admin_secret_id}'}",
  ]

  objectstorage_key_statements = var.objectstorage_key_id == null ? [] : [
    "Allow service objectstorage-${var.region} to use keys in compartment id ${var.compartment_id} where target.key.id = '${var.objectstorage_key_id}'",
  ]
}

resource "oci_identity_dynamic_group" "vms" {
  compartment_id = var.tenancy_id
  name           = "${var.name_prefix}-vms"
  description    = "Project 3D AI VMs of ${var.name_prefix}: read this install's Vault secrets, pull from OCIR"
  matching_rule  = local.matching_rule
  freeform_tags  = var.tags
}

resource "oci_identity_policy" "vms" {
  compartment_id = var.compartment_id
  name           = "${var.name_prefix}-vms"
  description    = "Project 3D AI ${var.name_prefix}: instance principal access for the VMs"
  statements     = concat(local.base_statements, local.db_secret_statements, local.objectstorage_key_statements)
  freeform_tags  = var.tags
}
