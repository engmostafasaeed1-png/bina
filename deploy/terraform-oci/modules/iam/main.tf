# Instance principal for this install's VMs: a dynamic group of exactly these instances, and a
# policy (attached to the install's compartment) that lets them
#   - read the secret bundles of THIS install's vault only (env files, OCIR pull token), and
#   - pull from OCIR repositories in the compartment.
# Also: Object Storage may manage the objects of the app's bucket (the lifecycle policy that
# expires old versions needs it). Optional statements: the DB system reads its admin password
# from the vault, and Object Storage uses the vault key to encrypt the bucket.
#
# The dynamic group lives at the tenancy. Creating it needs `manage dynamic-groups in tenancy`,
# which would let the installer put any instance in any group, so by default the customer's
# administrator creates it (name: dynamic_group_name, rule: output matching_rule) and this
# module only writes the policy. create_dynamic_group = true makes Terraform create it instead.
#
# Identity-domain tenancies: the dynamic group is in the Default domain. Check the group and
# policy in the console after apply (Identity > Domains > Default > Dynamic groups).

locals {
  matching_rule = "ANY {${join(", ", [for id in var.instance_ids : "instance.id = '${id}'"])}}"
  dg            = var.create_dynamic_group ? oci_identity_dynamic_group.vms[0].name : var.dynamic_group_name

  base_statements = [
    "Allow dynamic-group ${local.dg} to read secret-bundles in compartment id ${var.compartment_id} where target.vault.id = '${var.vault_id}'",
    "Allow dynamic-group ${local.dg} to read repos in compartment id ${var.compartment_id}",
    "Allow service objectstorage-${var.region} to manage object-family in compartment id ${var.compartment_id} where target.bucket.name = '${var.bucket_name}'",
  ]

  db_secret_statements = var.db_admin_secret_id == null ? [] : [
    "Allow any-user to read secret-bundles in compartment id ${var.compartment_id} where ALL {request.principal.type = 'postgresqldbsystem', target.secret.id = '${var.db_admin_secret_id}'}",
  ]

  objectstorage_key_statements = var.objectstorage_key_id == null ? [] : [
    "Allow service objectstorage-${var.region} to use keys in compartment id ${var.compartment_id} where target.key.id = '${var.objectstorage_key_id}'",
  ]
}

resource "oci_identity_dynamic_group" "vms" {
  count = var.create_dynamic_group ? 1 : 0

  compartment_id = var.tenancy_id
  name           = var.dynamic_group_name
  description    = "Project 3D AI VMs of ${var.name_prefix}: read this install's Vault secrets, pull from OCIR"
  matching_rule  = local.matching_rule
  freeform_tags  = var.tags
}

resource "oci_identity_policy" "vms" {
  compartment_id = var.compartment_id
  name           = "${var.name_prefix}-vms"
  description    = "Project 3D AI ${var.name_prefix}: instance principal and Object Storage access"
  statements     = concat(local.base_statements, local.db_secret_statements, local.objectstorage_key_statements)
  freeform_tags  = var.tags
}
