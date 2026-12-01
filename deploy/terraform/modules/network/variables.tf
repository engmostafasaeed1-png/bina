variable "name_prefix" {
  description = "Prefix for every resource name, for example \"p3d-prod\"."
  type        = string
}

variable "vpc_cidr" {
  description = "CIDR of the VPC."
  type        = string
  default     = "10.20.0.0/16"
}

variable "elb_subnet_cidr" {
  description = "Subnet for the dedicated ELB and the WAF engines. The app VMs accept port 80 only from here."
  type        = string
  default     = "10.20.0.0/24"
}

variable "app_subnet_cidr" {
  description = "Subnet for the app and worker VMs."
  type        = string
  default     = "10.20.10.0/24"
}

variable "data_subnet_cidr" {
  description = "Subnet for RDS for PostgreSQL. No internet route."
  type        = string
  default     = "10.20.20.0/24"
}

variable "admin_cidrs" {
  description = "CIDRs allowed to reach SSH (22) on the VMs, for example the VPN range. Keep it small; never 0.0.0.0/0."
  type        = list(string)

  validation {
    condition     = !contains(var.admin_cidrs, "0.0.0.0/0")
    error_message = "admin_cidrs must not contain 0.0.0.0/0."
  }
}

variable "nat_spec" {
  description = "NAT gateway size: 1 small (10k SNAT connections), 2 medium, 3 large, 4 extra-large."
  type        = string
  default     = "1"
}

variable "nat_bandwidth_mbps" {
  description = "Bandwidth of the NAT gateway's EIP, in Mbit/s (billed by traffic)."
  type        = number
  default     = 50
}

variable "tags" {
  description = "Tags added to the resources that accept them."
  type        = map(string)
  default     = {}
}
