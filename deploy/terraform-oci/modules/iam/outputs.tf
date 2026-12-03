output "dynamic_group_name" {
  value = local.dg
}

output "matching_rule" {
  description = "Matching rule for the dynamic group (give it to the customer's admin when create_dynamic_group = false)."
  value       = local.matching_rule
}

output "policy_statements" {
  value = oci_identity_policy.vms.statements
}
