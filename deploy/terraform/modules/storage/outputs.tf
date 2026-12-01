output "bucket_name" {
  value = huaweicloud_obs_bucket.this["primary"].bucket
}

output "copy_bucket_name" {
  value = huaweicloud_obs_bucket.this["copy"].bucket
}

output "bucket_domain_name" {
  value = huaweicloud_obs_bucket.this["primary"].bucket_domain_name
}
