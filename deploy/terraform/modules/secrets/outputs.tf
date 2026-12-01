output "secret_names" {
  description = "Full CSMS names, keyed by short name."
  value       = { for k, s in huaweicloud_csms_secret.this : k => s.name }
}
