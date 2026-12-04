# One Project 3D AI install in a customer's OCI tenancy. Copy this folder per customer
# (envs/<customer>), fill terraform.tfvars and backend.hcl, then follow
# docs/operations/oci-customer-install.md.

locals {
  name_prefix = "${var.project}-${var.install_name}"
  bucket_name = coalesce(var.bucket_name, "${var.project}-${var.install_name}-files")
  tags = {
    project    = var.project
    install    = var.install_name
    managed_by = "terraform"
  }
}

module "network" {
  source = "../../modules/network"

  compartment_id       = var.compartment_ocid
  name_prefix          = local.name_prefix
  vcn_cidr             = var.vcn_cidr
  lb_subnet_cidr       = cidrsubnet(var.vcn_cidr, 8, 0)
  app_subnet_cidr      = cidrsubnet(var.vcn_cidr, 8, 10)
  data_subnet_cidr     = cidrsubnet(var.vcn_cidr, 8, 20)
  lb_ingress_cidrs     = var.lb_ingress_cidrs
  bastion_client_cidrs = var.bastion_client_cidrs
  tags                 = local.tags
}

module "vault" {
  source = "../../modules/vault"

  compartment_id      = var.compartment_ocid
  name_prefix         = local.name_prefix
  key_protection_mode = var.vault_key_protection_mode
  tags                = local.tags
}

module "compute" {
  source = "../../modules/compute"

  tenancy_id       = var.tenancy_ocid
  compartment_id   = var.compartment_ocid
  name_prefix      = local.name_prefix
  subnet_id        = module.network.app_subnet_id
  app_nsg_id       = module.network.app_nsg_id
  worker_nsg_id    = module.network.worker_nsg_id
  app_count        = var.app_count
  worker_count     = var.worker_count
  shape            = var.vm_shape
  app_ocpus        = var.app_ocpus
  app_memory_gb    = var.app_memory_gb
  worker_ocpus     = var.worker_ocpus
  worker_memory_gb = var.worker_memory_gb
  image_id         = var.image_id
  ssh_public_key   = var.ssh_public_key
  tags             = local.tags
}

module "database" {
  source = "../../modules/database"

  compartment_id                = var.compartment_ocid
  name_prefix                   = local.name_prefix
  subnet_id                     = module.network.data_subnet_id
  nsg_id                        = module.network.db_nsg_id
  shape                         = var.db_shape
  ocpus                         = var.db_ocpus
  memory_gb                     = var.db_memory_gb
  instance_count                = var.db_instance_count
  config_id                     = var.db_config_id
  backup_retention_days         = var.db_backup_retention_days
  admin_username                = var.db_admin_username
  admin_password_secret_id      = var.db_admin_password_from_vault ? module.vault.secret_ids["db-admin-password"] : null
  admin_password_secret_version = var.db_admin_password_secret_version
  admin_password                = var.db_admin_password
  tags                          = local.tags

  # The PostgreSQL service must be allowed to read the admin password secret first.
  depends_on = [module.iam]
}

module "storage" {
  source = "../../modules/storage"

  compartment_id          = var.compartment_ocid
  bucket_name             = local.bucket_name
  kms_key_id              = var.bucket_encrypt_with_vault_key ? module.vault.key_id : null
  noncurrent_version_days = var.bucket_noncurrent_version_days
  tags                    = local.tags

  # The lifecycle policy needs the Object Storage service statement in the iam policy first.
  depends_on = [module.iam]
}

module "registry" {
  source = "../../modules/registry"

  compartment_id = var.compartment_ocid
  repo_prefix    = var.ocir_repo_prefix
  tags           = local.tags
}

module "iam" {
  source = "../../modules/iam"

  tenancy_id           = var.tenancy_ocid
  compartment_id       = var.compartment_ocid
  region               = var.region
  name_prefix          = local.name_prefix
  instance_ids         = module.compute.all_instance_ids
  create_dynamic_group = var.create_dynamic_group
  dynamic_group_name   = coalesce(var.dynamic_group_name, "${local.name_prefix}-vms")
  bucket_name          = local.bucket_name
  vault_id             = module.vault.vault_id
  db_admin_secret_id   = var.db_admin_password_from_vault ? module.vault.secret_ids["db-admin-password"] : null
  objectstorage_key_id = var.bucket_encrypt_with_vault_key ? module.vault.key_id : null
  tags                 = local.tags
}

module "edge" {
  source = "../../modules/edge"

  compartment_id      = var.compartment_ocid
  name_prefix         = local.name_prefix
  lb_subnet_id        = module.network.lb_subnet_id
  lb_nsg_id           = module.network.lb_nsg_id
  app_private_ips     = module.compute.app_private_ips
  certificate_ocid    = var.certificate_ocid
  lb_certificate_name = var.lb_certificate_name
  min_bandwidth_mbps  = var.lb_min_bandwidth_mbps
  max_bandwidth_mbps  = var.lb_max_bandwidth_mbps
  enable_waf          = var.enable_waf
  waf_block           = var.waf_block
  tags                = local.tags
}
