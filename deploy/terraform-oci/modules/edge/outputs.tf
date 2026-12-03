output "load_balancer_id" {
  value = oci_load_balancer_load_balancer.this.id
}

output "public_ip" {
  description = "Load balancer public address (the A record target)."
  value       = try([for ip in oci_load_balancer_load_balancer.this.ip_address_details : ip.ip_address if ip.is_public][0], null)
}

output "backend_set_name" {
  value = oci_load_balancer_backend_set.app.name
}

output "waf_id" {
  value = try(oci_waf_web_app_firewall.this[0].id, null)
}
