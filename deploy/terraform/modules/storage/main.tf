# Two private, versioned, encrypted OBS buckets.
#
# Daily copy: the Riyadh region is the only Huawei Cloud region in Saudi Arabia,
# so cross-region replication would move data out of the Kingdom. The provider
# docs checked for this kit also did not show a huaweicloud OBS replication
# resource. The copy bucket is therefore in the same region, and the daily copy
# is a scheduled job (obsutil sync / rclone on the worker VM, or OBS Data
# Replication Service configured in the console). See README.

locals {
  buckets = {
    primary = { name = var.bucket_name, noncurrent_days = var.noncurrent_version_days }
    copy    = { name = var.copy_bucket_name, noncurrent_days = var.copy_noncurrent_version_days }
  }
}

resource "huaweicloud_obs_bucket" "this" {
  for_each = local.buckets

  bucket        = each.value.name
  acl           = "private"
  storage_class = "STANDARD"
  versioning    = true
  multi_az      = var.multi_az
  force_destroy = false

  encryption    = true
  sse_algorithm = var.sse_algorithm
  kms_key_id    = var.sse_algorithm == "kms" ? var.kms_key_id : null

  lifecycle_rule {
    name    = "expire-old-versions"
    enabled = true

    noncurrent_version_expiration {
      days = each.value.noncurrent_days
    }

    abort_incomplete_multipart_upload {
      days = 7
    }
  }

  tags = merge(var.tags, { purpose = each.key })

  lifecycle {
    prevent_destroy = true
  }
}
