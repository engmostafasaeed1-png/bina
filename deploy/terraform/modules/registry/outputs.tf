output "organization_name" {
  value = huaweicloud_swr_organization.this.name
}

output "login_server" {
  description = "Registry host for docker login / image names."
  value       = huaweicloud_swr_organization.this.login_server
}
