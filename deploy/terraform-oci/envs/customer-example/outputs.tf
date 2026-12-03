output "app_url" {
  value = "https://${var.app_domain}"
}

output "lb_public_ip" {
  description = "Point the app_domain A record here."
  value       = module.edge.public_ip
}

output "lb_cidr_for_trusted_proxies" {
  description = "MANARA_ELB_SUBNETS and the ELB part of MANARA_PROXY_CIDRS in app.env."
  value       = module.network.lb_subnet_cidr
}

output "app_private_ips" {
  description = "MANARA_APP_HOSTS (space-separated) in the deploy conf."
  value       = module.compute.app_private_ips
}

output "worker_private_ips" {
  description = "MANARA_WORKER_HOSTS in the deploy conf."
  value       = module.compute.worker_private_ips
}

output "app_instance_ids" {
  value = module.compute.app_instance_ids
}

output "worker_instance_ids" {
  value = module.compute.worker_instance_ids
}

output "image_id" {
  value = module.compute.image_id
}

output "bastion_id" {
  value = module.network.bastion_id
}

output "db_system_id" {
  value = module.database.db_system_id
}

output "db_host" {
  description = "RDS_HOST in the env files (private endpoint of the primary)."
  value       = coalesce(module.database.primary_fqdn, module.database.primary_ip, "see the console")
}

output "db_port" {
  value = module.database.port
}

output "db_admin_username" {
  value = module.database.admin_username
}

output "object_storage_namespace" {
  value = module.storage.namespace
}

output "bucket_name" {
  value = module.storage.bucket_name
}

output "s3_endpoint" {
  description = "BINA_S3_ENDPOINT (path-style, BINA_S3_REGION = the region)."
  value       = "https://${module.storage.namespace}.compat.objectstorage.${var.region}.oraclecloud.com"
}

output "ocir_registry" {
  description = "MANARA_REGISTRY. The region-key form (for example <key>.ocir.io) also works; check the console."
  value       = "${var.region}.ocir.io"
}

output "ocir_org" {
  description = "MANARA_ORG: <namespace>/<repo prefix>."
  value       = var.ocir_repo_prefix == "" ? module.storage.namespace : "${module.storage.namespace}/${var.ocir_repo_prefix}"
}

output "vault_id" {
  description = "MANARA_OCI_VAULT_ID for scripts/oci-fetch-env.sh."
  value       = module.vault.vault_id
}

output "secret_names" {
  value = module.vault.secret_names
}

output "secret_prefix" {
  description = "MANARA_OCI_SECRET_PREFIX for scripts/oci-fetch-env.sh."
  value       = local.name_prefix
}

output "dynamic_group_name" {
  value = module.iam.dynamic_group_name
}

output "dynamic_group_matching_rule" {
  description = "Give this rule to the customer's admin to create (or update) the dynamic group."
  value       = module.iam.matching_rule
}
