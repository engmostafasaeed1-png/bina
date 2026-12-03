variable "compartment_id" {
  type = string
}

variable "name_prefix" {
  type = string
}

variable "lb_subnet_id" {
  type = string
}

variable "lb_nsg_id" {
  type = string
}

variable "app_private_ips" {
  description = "Private IPs of the app VMs (backend set on port 80)."
  type        = list(string)
}

variable "certificate_ocid" {
  description = "OCID of a certificate in OCI Certificates (imported in the console). Recommended."
  type        = string
  default     = null
}

variable "lb_certificate_name" {
  description = "Name of a certificate uploaded to the load balancer by hand. Used only when certificate_ocid is null."
  type        = string
  default     = null
}

variable "cipher_suite_name" {
  description = "Predefined LB cipher suite for TLS 1.2/1.3. Check the names the console lists (Load balancer > Cipher suites)."
  type        = string
  default     = "oci-default-http2-tls-12-13-ssl-cipher-suite-v1"
}

variable "min_bandwidth_mbps" {
  type    = number
  default = 10
}

variable "max_bandwidth_mbps" {
  type    = number
  default = 100
}

variable "idle_timeout_seconds" {
  description = "Listener idle timeout. Long AI answers stream server-sent events; 600 s matches the Huawei kit."
  type        = number
  default     = 600
}

variable "health_check_path" {
  description = "Readiness through Caddy (database, object storage, Keycloak)."
  type        = string
  default     = "/api/health/ready"
}

variable "health_check_interval_ms" {
  type    = number
  default = 10000
}

variable "health_check_timeout_ms" {
  description = "Readiness worst case is about 3 s; keep at least 4000."
  type        = number
  default     = 5000

  validation {
    condition     = var.health_check_timeout_ms >= 4000
    error_message = "health_check_timeout_ms must be at least 4000."
  }
}

variable "enable_waf" {
  type    = bool
  default = true
}

variable "waf_block" {
  description = "false = detect and log only (first week); true = return 403 on a match."
  type        = bool
  default     = false
}

variable "waf_protection_capability_keys" {
  description = "WAF protection capability keys (OWASP groups). Check the keys in the console before the first apply."
  type        = list(string)
  default = [
    "9300000", # SQL injection (collaborative group): verify in the console
    "9410000", # Cross-site scripting (collaborative group): verify in the console
  ]
}

variable "waf_body_inspection_limit_bytes" {
  type    = number
  default = 8192
}

variable "tags" {
  type    = map(string)
  default = {}
}
