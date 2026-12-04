# Private, versioned Object Storage bucket for documents and drawings. The app reaches it through
# the S3-compatible endpoint https://<namespace>.compat.objectstorage.<region>.oraclecloud.com
# with path-style addressing and a customer secret key (created by hand for a dedicated user,
# never by Terraform, so the key is not in state).
#
# Copies: versioning keeps old versions for noncurrent_version_days. A second copy in another
# region (bucket replication) would move files out of the region; it is off unless the customer
# asks for it and has a second in-Kingdom region (see the runbook).

data "oci_objectstorage_namespace" "this" {
  compartment_id = var.compartment_id
}

resource "oci_objectstorage_bucket" "this" {
  compartment_id        = var.compartment_id
  namespace             = data.oci_objectstorage_namespace.this.namespace
  name                  = var.bucket_name
  access_type           = "NoPublicAccess"
  storage_tier          = "Standard"
  versioning            = "Enabled"
  auto_tiering          = "Disabled"
  object_events_enabled = false
  kms_key_id            = var.kms_key_id
  freeform_tags         = var.tags

  lifecycle {
    prevent_destroy = true
  }
}

resource "oci_objectstorage_object_lifecycle_policy" "this" {
  namespace = data.oci_objectstorage_namespace.this.namespace
  bucket    = oci_objectstorage_bucket.this.name

  rules {
    name        = "expire-old-versions"
    action      = "DELETE"
    target      = "previous-object-versions"
    is_enabled  = true
    time_amount = var.noncurrent_version_days
    time_unit   = "DAYS"
  }

  rules {
    name        = "abort-incomplete-uploads"
    action      = "ABORT"
    target      = "multipart-uploads"
    is_enabled  = true
    time_amount = 7
    time_unit   = "DAYS"
  }
}
