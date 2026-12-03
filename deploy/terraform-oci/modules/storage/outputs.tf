output "namespace" {
  description = "Object Storage namespace of the tenancy (also the OCIR namespace)."
  value       = data.oci_objectstorage_namespace.this.namespace
}

output "bucket_name" {
  value = oci_objectstorage_bucket.this.name
}
