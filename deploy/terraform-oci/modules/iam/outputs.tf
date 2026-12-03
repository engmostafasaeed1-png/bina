output "dynamic_group_name" {
  value = oci_identity_dynamic_group.vms.name
}

output "policy_statements" {
  value = oci_identity_policy.vms.statements
}
