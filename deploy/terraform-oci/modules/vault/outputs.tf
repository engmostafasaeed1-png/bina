output "vault_id" {
  value = oci_kms_vault.this.id
}

output "key_id" {
  value = oci_kms_key.this.id
}

output "secret_ids" {
  description = "Secret OCIDs, keyed by short name."
  value       = { for k, s in oci_vault_secret.this : k => s.id }
}

output "secret_names" {
  description = "Full secret names, keyed by short name."
  value       = { for k, s in oci_vault_secret.this : k => s.secret_name }
}
