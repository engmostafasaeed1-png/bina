# OCI Database with PostgreSQL 16 in the private data subnet: one primary plus optional extra
# nodes (instance_count), automatic daily backups with a retention variable.
#
# The admin password comes from an OCI Vault secret (password_type VAULT_SECRET), so it never
# enters Terraform state. Set the secret's value in the console BEFORE the database is created
# (runbook, step "Vault values first"). A plain-text password is possible as a fallback
# (TF_VAR_db_admin_password); it is then stored in state.
#
# pgvector: `CREATE EXTENSION vector` as the admin user, once, in database bina
# (deploy/production/db/oci-init.sql). Verify in the customer's console that the extension is
# offered for the chosen version, and whether it must first be allowed in a custom
# configuration (config_id).

locals {
  use_vault_password = var.admin_password_secret_id != null
}

resource "oci_psql_db_system" "this" {
  compartment_id = var.compartment_id
  display_name   = "${var.name_prefix}-pg"
  description    = "Project 3D AI: databases bina and keycloak"
  db_version     = var.postgres_version

  shape                       = var.shape
  instance_ocpu_count         = var.ocpus
  instance_memory_size_in_gbs = var.memory_gb
  instance_count              = var.instance_count
  config_id                   = var.config_id

  network_details {
    subnet_id = var.subnet_id
    nsg_ids   = [var.nsg_id]
  }

  storage_details {
    system_type           = "OCI_OPTIMIZED_STORAGE"
    is_regionally_durable = var.storage_regionally_durable
    availability_domain   = var.storage_regionally_durable ? null : var.availability_domain
  }

  credentials {
    username = var.admin_username

    password_details {
      password_type  = local.use_vault_password ? "VAULT_SECRET" : "PLAIN_TEXT"
      secret_id      = local.use_vault_password ? var.admin_password_secret_id : null
      secret_version = local.use_vault_password ? var.admin_password_secret_version : null
      password       = local.use_vault_password ? null : var.admin_password
    }
  }

  management_policy {
    maintenance_window_start = var.maintenance_window_start

    backup_policy {
      kind           = "DAILY"
      backup_start   = var.backup_start
      retention_days = var.backup_retention_days
    }
  }

  freeform_tags = var.tags

  lifecycle {
    prevent_destroy = true
    # The admin password is rotated outside Terraform.
    ignore_changes = [credentials]

    precondition {
      condition     = var.admin_password_secret_id != null || var.admin_password != null
      error_message = "Give admin_password_secret_id (recommended) or admin_password."
    }
  }
}

# Private endpoint of the primary (address, FQDN, port and the CA certificate for sslmode=verify-full).
data "oci_psql_db_system_connection_detail" "this" {
  db_system_id = oci_psql_db_system.this.id
}
