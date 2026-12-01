output "loadbalancer_id" {
  value = huaweicloud_elb_loadbalancer.this.id
}

output "public_ip" {
  description = "ELB public address (the A record target)."
  value       = huaweicloud_elb_loadbalancer.this.ipv4_eip
}

output "https_listener_id" {
  value = huaweicloud_elb_listener.https.id
}

output "waf_instance_id" {
  value = try(huaweicloud_waf_dedicated_instance.this[0].id, null)
}
