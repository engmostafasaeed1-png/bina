output "app_instance_ids" {
  value = [for k, v in oci_core_instance.this : v.id if startswith(k, "app-")]
}

output "app_private_ips" {
  value = [for k, v in oci_core_instance.this : v.private_ip if startswith(k, "app-")]
}

output "worker_instance_ids" {
  value = [for k, v in oci_core_instance.this : v.id if startswith(k, "worker-")]
}

output "worker_private_ips" {
  value = [for k, v in oci_core_instance.this : v.private_ip if startswith(k, "worker-")]
}

output "all_instance_ids" {
  description = "Every VM of this install (for the dynamic group)."
  value       = [for v in oci_core_instance.this : v.id]
}

output "image_id" {
  description = "Image the lookup resolved to (check it before the first apply, then pin it)."
  value       = local.image_id
}
