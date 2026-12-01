variable "bucket_name" {
  description = "Primary bucket name (globally unique, lowercase)."
  type        = string
}

variable "copy_bucket_name" {
  description = "Second bucket that receives the daily copy."
  type        = string
}

variable "sse_algorithm" {
  description = "Server-side encryption: \"kms\" (SSE-KMS) or \"AES256\" (SSE-OBS)."
  type        = string
  default     = "kms"
}

variable "kms_key_id" {
  description = "KMS key for SSE-KMS. Null = the OBS default key."
  type        = string
  default     = null
}

variable "multi_az" {
  description = "Store objects across AZs. Cannot be changed after the bucket is created."
  type        = bool
  default     = true
}

variable "noncurrent_version_days" {
  description = "Delete old object versions after this many days in the primary bucket."
  type        = number
  default     = 90
}

variable "copy_noncurrent_version_days" {
  description = "Delete old object versions after this many days in the copy bucket."
  type        = number
  default     = 30
}

variable "tags" {
  type    = map(string)
  default = {}
}
