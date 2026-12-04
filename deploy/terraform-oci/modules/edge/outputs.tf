output "load_balancer_id" {
  value = oci_load_balancer_load_balancer.this.id
}

output "public_ip" {
  description = "Load balancer public address, reserved (the A record target)."
  value       = oci_core_public_ip.lb.ip_address
}

output "backend_set_name" {
  value = oci_load_balancer_backend_set.app.name
}

output "waf_id" {
  value = try(oci_waf_web_app_firewall.this[0].id, null)
}
