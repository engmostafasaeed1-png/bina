data "huaweicloud_availability_zones" "this" {}

locals {
  name_prefix = "${var.project}-${var.environment}"
  azs         = slice(data.huaweicloud_availability_zones.this.names, 0, var.az_count)
  tags = {
    project     = var.project
    environment = var.environment
    managed_by  = "terraform"
  }
}

module "network" {
  source = "../../modules/network"

  name_prefix        = local.name_prefix
  vpc_cidr           = var.vpc_cidr
  elb_subnet_cidr    = cidrsubnet(var.vpc_cidr, 8, 0)
  app_subnet_cidr    = cidrsubnet(var.vpc_cidr, 8, 10)
  data_subnet_cidr   = cidrsubnet(var.vpc_cidr, 8, 20)
  admin_cidrs        = var.admin_cidrs
  nat_spec           = var.nat_spec
  nat_bandwidth_mbps = var.nat_bandwidth_mbps
  tags               = local.tags
}

module "compute" {
  source = "../../modules/compute"

  name_prefix              = local.name_prefix
  availability_zones       = local.azs
  subnet_id                = module.network.app_subnet_id
  app_security_group_id    = module.network.app_security_group_id
  worker_security_group_id = module.network.worker_security_group_id
  app_count                = var.app_count
  worker_count             = var.worker_count
  app_vcpus                = var.app_vcpus
  app_memory_gb            = var.app_memory_gb
  worker_vcpus             = var.worker_vcpus
  worker_memory_gb         = var.worker_memory_gb
  app_flavor_id            = var.app_flavor_id
  worker_flavor_id         = var.worker_flavor_id
  image_name_regex         = var.image_name_regex
  key_pair                 = var.key_pair
  agency_name              = var.agency_name
  tags                     = local.tags
}

module "database" {
  source = "../../modules/database"

  name_prefix        = local.name_prefix
  vpc_id             = module.network.vpc_id
  subnet_id          = module.network.data_subnet_id
  security_group_id  = module.network.db_security_group_id
  availability_zones = var.db_ha ? slice(local.azs, 0, 2) : [local.azs[0]]
  vcpus              = var.db_vcpus
  memory_gb          = var.db_memory_gb
  flavor             = var.db_flavor
  volume_size_gb     = var.db_volume_size_gb
  backup_keep_days   = var.db_backup_keep_days
  root_password      = var.db_root_password
  tags               = local.tags
}

module "storage" {
  source = "../../modules/storage"

  bucket_name      = "${var.bucket_prefix}-${var.environment}-files"
  copy_bucket_name = "${var.bucket_prefix}-${var.environment}-files-copy"
  tags             = local.tags
}

module "registry" {
  source = "../../modules/registry"

  organization_name = var.swr_organization
}

module "edge" {
  source = "../../modules/edge"

  name_prefix           = local.name_prefix
  vpc_id                = module.network.vpc_id
  availability_zones    = local.azs
  elb_ipv4_subnet_id    = module.network.elb_ipv4_subnet_id
  member_ipv4_subnet_id = module.network.app_ipv4_subnet_id
  app_private_ips       = module.compute.app_private_ips
  certificate_id        = var.elb_certificate_id
  l7_flavor_id          = var.elb_l7_flavor_id
  bandwidth_mbps        = var.elb_bandwidth_mbps
  app_domain            = var.app_domain
  dns_zone_id           = var.dns_zone_id
  enable_waf            = var.enable_waf
  waf_subnet_id         = module.network.elb_subnet_id
  waf_security_group_id = module.network.waf_security_group_id
  waf_ecs_flavor        = var.waf_ecs_flavor
  tags                  = local.tags
}

module "secrets" {
  source = "../../modules/secrets"

  name_prefix = local.name_prefix
}
