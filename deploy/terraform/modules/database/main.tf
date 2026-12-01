# RDS for PostgreSQL 16: primary/standby across two AZs (or single for staging),
# private only (no EIP is bound), automated backups with PITR.
#
# pgvector: Huawei RDS enables extensions through
#   SELECT control_extension('create', 'vector');
# run as root once per database. That is a manual step (see README).

locals {
  ha = length(var.availability_zones) == 2
}

data "huaweicloud_rds_flavors" "this" {
  db_type       = "PostgreSQL"
  db_version    = var.postgres_version
  instance_mode = local.ha ? "ha" : "single"
  vcpus         = var.vcpus
  memory        = var.memory_gb
}

resource "huaweicloud_rds_instance" "this" {
  name                = "${var.name_prefix}-pg"
  flavor              = var.flavor != null ? var.flavor : try(data.huaweicloud_rds_flavors.this.flavors[0].name, null)
  availability_zone   = var.availability_zones
  ha_replication_mode = local.ha ? var.ha_replication_mode : null

  vpc_id            = var.vpc_id
  subnet_id         = var.subnet_id
  security_group_id = var.security_group_id

  db {
    type     = "PostgreSQL"
    version  = var.postgres_version
    password = var.root_password
    port     = 5432
  }

  volume {
    type = var.volume_type
    size = var.volume_size_gb
  }

  backup_strategy {
    start_time = var.backup_start_time
    keep_days  = var.backup_keep_days
  }

  tags = var.tags

  lifecycle {
    prevent_destroy = true
    # The root password is rotated outside Terraform.
    ignore_changes = [db[0].password]
  }
}
