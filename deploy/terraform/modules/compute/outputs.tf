output "app_instance_ids" {
  value = huaweicloud_compute_instance.app[*].id
}

output "app_private_ips" {
  value = huaweicloud_compute_instance.app[*].access_ip_v4
}

output "worker_instance_ids" {
  value = huaweicloud_compute_instance.worker[*].id
}

output "worker_private_ips" {
  value = huaweicloud_compute_instance.worker[*].access_ip_v4
}

output "image_id" {
  description = "Ubuntu image the lookup resolved to (check it before the first apply)."
  value       = data.huaweicloud_images_image.ubuntu.id
}
