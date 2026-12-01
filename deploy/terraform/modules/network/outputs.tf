output "vpc_id" {
  value = huaweicloud_vpc.this.id
}

output "elb_subnet_id" {
  description = "Subnet id (network id) of the ELB subnet."
  value       = huaweicloud_vpc_subnet.elb.id
}

output "elb_ipv4_subnet_id" {
  description = "IPv4 subnet id of the ELB subnet, for the ELB's ipv4_subnet_id."
  value       = huaweicloud_vpc_subnet.elb.ipv4_subnet_id
}

output "elb_subnet_cidr" {
  value = var.elb_subnet_cidr
}

output "app_subnet_id" {
  description = "Subnet id (network id) of the app subnet, for ECS."
  value       = huaweicloud_vpc_subnet.app.id
}

output "app_ipv4_subnet_id" {
  description = "IPv4 subnet id of the app subnet, for ELB members."
  value       = huaweicloud_vpc_subnet.app.ipv4_subnet_id
}

output "data_subnet_id" {
  description = "Subnet id (network id) of the data subnet, for RDS."
  value       = huaweicloud_vpc_subnet.data.id
}

output "app_security_group_id" {
  value = huaweicloud_networking_secgroup.app.id
}

output "worker_security_group_id" {
  value = huaweicloud_networking_secgroup.worker.id
}

output "db_security_group_id" {
  value = huaweicloud_networking_secgroup.db.id
}

output "waf_security_group_id" {
  value = huaweicloud_networking_secgroup.waf.id
}

output "nat_egress_ip" {
  description = "Public address the VMs use for outbound traffic (allow-list it at third parties if needed)."
  value       = huaweicloud_vpc_eip.nat.address
}
