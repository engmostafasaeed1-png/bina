output "vcn_id" {
  value = oci_core_vcn.this.id
}

output "lb_subnet_id" {
  value = oci_core_subnet.lb.id
}

output "lb_subnet_cidr" {
  description = "The load balancer reaches Caddy from addresses in this subnet (MANARA_ELB_SUBNETS, BINA_TRUSTED_PROXIES)."
  value       = var.lb_subnet_cidr
}

output "app_subnet_id" {
  value = oci_core_subnet.app.id
}

output "data_subnet_id" {
  value = oci_core_subnet.data.id
}

output "lb_nsg_id" {
  value = oci_core_network_security_group.this["lb"].id
}

output "app_nsg_id" {
  value = oci_core_network_security_group.this["app"].id
}

output "worker_nsg_id" {
  value = oci_core_network_security_group.this["worker"].id
}

output "db_nsg_id" {
  value = oci_core_network_security_group.this["db"].id
}

output "bastion_id" {
  value = oci_bastion_bastion.this.id
}

output "bastion_private_ip" {
  value = oci_bastion_bastion.this.private_endpoint_ip_address
}
