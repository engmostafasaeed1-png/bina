output "instance_id" {
  value = huaweicloud_rds_instance.this.id
}

output "private_ip" {
  description = "Private address of the primary (the floating IP follows the primary on failover)."
  value       = try(huaweicloud_rds_instance.this.private_ips[0], null)
}

output "private_dns_names" {
  value = huaweicloud_rds_instance.this.private_dns_names
}

output "port" {
  value = 5432
}

output "flavor" {
  value = huaweicloud_rds_instance.this.flavor
}
