# Private OCIR repositories for the release images. Image paths:
#   <registry host>/<namespace>/<repo_prefix>/manara-backend:<sha>   (repo_prefix may be empty)
# so MANARA_ORG in deploy.conf is "<namespace>/<repo_prefix>" (or just "<namespace>").
# Immutable tags: a pushed <sha> can never be overwritten.

locals {
  prefix = var.repo_prefix == "" ? "" : "${var.repo_prefix}/"
}

resource "oci_artifacts_container_repository" "this" {
  for_each = toset(var.images)

  compartment_id = var.compartment_id
  display_name   = "${local.prefix}${each.value}"
  is_public      = false
  is_immutable   = var.immutable_tags
  freeform_tags  = var.tags
}
