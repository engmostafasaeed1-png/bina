variable "name_prefix" {
  type = string
}

variable "vpc_id" {
  type = string
}

variable "availability_zones" {
  description = "AZs the dedicated ELB runs in (use two in production)."
  type        = list(string)
}

variable "elb_ipv4_subnet_id" {
  description = "IPv4 subnet id of the ELB subnet."
  type        = string
}

variable "member_ipv4_subnet_id" {
  description = "IPv4 subnet id of the app subnet (backend members)."
  type        = string
}

variable "app_private_ips" {
  description = "Private IPs of the app VMs (backend pool on port 80)."
  type        = list(string)
}

variable "certificate_id" {
  description = "ELB certificate id for the HTTPS listener. Upload the certificate in the ELB console first (keeps the private key out of state)."
  type        = string
}

variable "l7_flavor_id" {
  description = "Pin the ELB L7 flavor. Null = first L7 flavor the lookup returns (check it)."
  type        = string
  default     = null
}

variable "bandwidth_mbps" {
  description = "Bandwidth of the ELB's EIP in Mbit/s (billed by traffic)."
  type        = number
  default     = 100
}

variable "health_check_path" {
  type    = string
  default = "/api/health/ready"
}

variable "health_check_timeout" {
  description = "Seconds to wait for /api/health/ready (it checks DB, OBS and Keycloak; must be at least 4)."
  type        = number
  default     = 5

  validation {
    condition     = var.health_check_timeout >= 4
    error_message = "health_check_timeout must be at least 4 seconds."
  }
}

variable "health_check_interval" {
  description = "Seconds between checks; must exceed the timeout."
  type        = number
  default     = 10
}

variable "app_domain" {
  description = "Full host name of the app, for example \"app.example.sa\" (no trailing dot)."
  type        = string
}

variable "dns_zone_id" {
  description = "Huawei Cloud DNS public zone id that holds app_domain. Null = no record (manage DNS elsewhere)."
  type        = string
  default     = null
}

variable "enable_waf" {
  description = "Create a dedicated WAF engine and protect the ELB in ELB mode."
  type        = bool
  default     = true
}

variable "waf_subnet_id" {
  description = "Subnet id (network id) for the WAF engine."
  type        = string
  default     = null
}

variable "waf_security_group_id" {
  type    = string
  default = null
}

variable "waf_specification_code" {
  description = "WAF engine spec: waf.instance.professional (WI-500) or waf.instance.enterprise (WI-100)."
  type        = string
  default     = "waf.instance.professional"
}

variable "waf_ecs_flavor" {
  description = "ECS flavor id for the WAF engine (see WAF docs for the supported sizes)."
  type        = string
  default     = null
}

variable "tags" {
  type    = map(string)
  default = {}
}
