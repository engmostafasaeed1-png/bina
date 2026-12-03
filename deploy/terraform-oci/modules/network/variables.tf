variable "compartment_id" {
  description = "OCID of the compartment that holds this install."
  type        = string
}

variable "name_prefix" {
  description = "Prefix for every resource name, for example \"p3dai-acme\"."
  type        = string
}

variable "vcn_cidr" {
  description = "CIDR of the VCN. Must not overlap the customer's other networks if they peer it."
  type        = string
  default     = "10.40.0.0/16"
}

variable "vcn_dns_label" {
  description = "DNS label of the VCN: letters and digits, starting with a letter, at most 15 characters."
  type        = string
  default     = "p3dai"

  validation {
    condition     = can(regex("^[a-z][a-z0-9]{0,14}$", var.vcn_dns_label))
    error_message = "vcn_dns_label: lower-case letters and digits, starting with a letter, at most 15 characters."
  }
}

variable "lb_subnet_cidr" {
  description = "Public subnet for the load balancer only."
  type        = string
  default     = "10.40.0.0/24"
}

variable "app_subnet_cidr" {
  description = "Private subnet for the app and worker VMs (and the bastion's private endpoint)."
  type        = string
  default     = "10.40.10.0/24"
}

variable "data_subnet_cidr" {
  description = "Private subnet for OCI Database with PostgreSQL. No internet route."
  type        = string
  default     = "10.40.20.0/24"
}

variable "lb_ingress_cidrs" {
  description = "Client ranges allowed to reach the load balancer on 80/443. 0.0.0.0/0 for a public app; the customer's office/VPN ranges for an internal one."
  type        = list(string)
  default     = ["0.0.0.0/0"]
}

variable "bastion_client_cidrs" {
  description = "Public ranges allowed to open OCI Bastion sessions (our and the customer's operator networks). Never 0.0.0.0/0."
  type        = list(string)

  validation {
    condition     = length(var.bastion_client_cidrs) > 0 && !contains(var.bastion_client_cidrs, "0.0.0.0/0")
    error_message = "bastion_client_cidrs must list at least one range and must not contain 0.0.0.0/0."
  }
}

variable "bastion_max_session_ttl_seconds" {
  description = "Longest bastion session, in seconds (OCI allows up to 10800)."
  type        = number
  default     = 10800
}

variable "tags" {
  description = "Freeform tags for the resources that accept them."
  type        = map(string)
  default     = {}
}
