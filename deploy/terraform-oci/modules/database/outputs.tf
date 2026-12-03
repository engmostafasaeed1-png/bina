output "db_system_id" {
  value = oci_psql_db_system.this.id
}

output "primary_ip" {
  description = "Private address of the primary endpoint (RDS_HOST in the env files)."
  value       = try(data.oci_psql_db_system_connection_detail.this.primary_db_endpoint[0].ip_address, null)
}

output "primary_fqdn" {
  value = try(data.oci_psql_db_system_connection_detail.this.primary_db_endpoint[0].fqdn, null)
}

output "port" {
  value = try(data.oci_psql_db_system_connection_detail.this.primary_db_endpoint[0].port, 5432)
}

output "ca_certificate" {
  description = "CA certificate of the DB endpoint, for sslmode=verify-full (public data)."
  value       = try(data.oci_psql_db_system_connection_detail.this.ca_certificate, null)
}

output "admin_username" {
  value = var.admin_username
}
