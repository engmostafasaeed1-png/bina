variable "compartment_id" {
  type = string
}

variable "bucket_name" {
  description = "Bucket name, unique in the tenancy's namespace (lower case, digits, - and _)."
  type        = string
}

variable "kms_key_id" {
  description = "Vault key OCID that encrypts the bucket. Null = Oracle-managed keys. Object Storage needs a policy to use the key (iam module)."
  type        = string
  default     = null
}

variable "noncurrent_version_days" {
  description = "Days old object versions are kept before they are deleted."
  type        = number
  default     = 90
}

variable "tags" {
  type    = map(string)
  default = {}
}
