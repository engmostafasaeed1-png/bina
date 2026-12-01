output "app_url" {
  value = "https://${var.app_domain}"
}

output "elb_public_ip" {
  value = module.edge.public_ip
}

output "nat_egress_ip" {
  value = module.network.nat_egress_ip
}

output "app_private_ips" {
  value = module.compute.app_private_ips
}

output "worker_private_ips" {
  value = module.compute.worker_private_ips
}

output "db_private_ip" {
  value = module.database.private_ip
}

output "db_port" {
  value = module.database.port
}

output "bucket_name" {
  value = module.storage.bucket_name
}

output "copy_bucket_name" {
  value = module.storage.copy_bucket_name
}

output "registry" {
  value = "${module.registry.login_server}/${module.registry.organization_name}"
}

output "secret_names" {
  value = module.secrets.secret_names
}

output "elb_cidr_for_trusted_proxies" {
  description = "Range to put in BINA_TRUSTED_PROXIES (the ELB reaches Caddy from this subnet)."
  value       = module.network.elb_subnet_cidr
}
