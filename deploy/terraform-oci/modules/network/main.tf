# VCN with three subnets, gateways, route tables, network security groups (NSGs) and the
# OCI Bastion for operator SSH.
#
#   lb    public subnet: the flexible load balancer only (internet gateway)
#   app   private subnet: app and worker VMs (NAT gateway for the internet, service gateway
#         for OCIR, Object Storage and Vault); no public IPs are allowed on VNICs here
#   data  private subnet: OCI Database with PostgreSQL (service gateway only, no internet)
#
# Every allowed flow is an NSG rule below. The subnets carry one empty security list each, and
# the VCN's default security list (which allows SSH from anywhere) is emptied as well, so the
# NSGs are the only rules that apply.

data "oci_core_services" "all" {
  filter {
    name   = "name"
    values = ["All .* Services In Oracle Services Network"]
    regex  = true
  }
}

resource "oci_core_vcn" "this" {
  compartment_id = var.compartment_id
  display_name   = "${var.name_prefix}-vcn"
  cidr_blocks    = [var.vcn_cidr]
  dns_label      = var.vcn_dns_label
  freeform_tags  = var.tags
}

# The default security list allows SSH from 0.0.0.0/0. Take it over and leave it empty.
resource "oci_core_default_security_list" "this" {
  manage_default_resource_id = oci_core_vcn.this.default_security_list_id
  display_name               = "${var.name_prefix}-default-empty"
  freeform_tags              = var.tags
}

resource "oci_core_security_list" "empty" {
  compartment_id = var.compartment_id
  vcn_id         = oci_core_vcn.this.id
  display_name   = "${var.name_prefix}-empty"
  freeform_tags  = var.tags
}

# ---------------------------------------------------------------- gateways

resource "oci_core_internet_gateway" "this" {
  compartment_id = var.compartment_id
  vcn_id         = oci_core_vcn.this.id
  display_name   = "${var.name_prefix}-igw"
  enabled        = true
  freeform_tags  = var.tags
}

resource "oci_core_nat_gateway" "this" {
  compartment_id = var.compartment_id
  vcn_id         = oci_core_vcn.this.id
  display_name   = "${var.name_prefix}-nat"
  freeform_tags  = var.tags
}

resource "oci_core_service_gateway" "this" {
  compartment_id = var.compartment_id
  vcn_id         = oci_core_vcn.this.id
  display_name   = "${var.name_prefix}-sgw"
  freeform_tags  = var.tags

  services {
    service_id = data.oci_core_services.all.services[0].id
  }
}

# ---------------------------------------------------------------- route tables

resource "oci_core_route_table" "public" {
  compartment_id = var.compartment_id
  vcn_id         = oci_core_vcn.this.id
  display_name   = "${var.name_prefix}-rt-public"
  freeform_tags  = var.tags

  route_rules {
    network_entity_id = oci_core_internet_gateway.this.id
    destination       = "0.0.0.0/0"
    destination_type  = "CIDR_BLOCK"
    description       = "Internet (load balancer only)"
  }
}

resource "oci_core_route_table" "app" {
  compartment_id = var.compartment_id
  vcn_id         = oci_core_vcn.this.id
  display_name   = "${var.name_prefix}-rt-app"
  freeform_tags  = var.tags

  route_rules {
    network_entity_id = oci_core_nat_gateway.this.id
    destination       = "0.0.0.0/0"
    destination_type  = "CIDR_BLOCK"
    description       = "Outbound internet through NAT (apt, Docker Hub, AI API, SMTP)"
  }

  route_rules {
    network_entity_id = oci_core_service_gateway.this.id
    destination       = data.oci_core_services.all.services[0].cidr_block
    destination_type  = "SERVICE_CIDR_BLOCK"
    description       = "OCI services (OCIR, Object Storage, Vault) without the internet"
  }
}

resource "oci_core_route_table" "data" {
  compartment_id = var.compartment_id
  vcn_id         = oci_core_vcn.this.id
  display_name   = "${var.name_prefix}-rt-data"
  freeform_tags  = var.tags

  route_rules {
    network_entity_id = oci_core_service_gateway.this.id
    destination       = data.oci_core_services.all.services[0].cidr_block
    destination_type  = "SERVICE_CIDR_BLOCK"
    description       = "OCI services only; no internet route"
  }
}

# ---------------------------------------------------------------- subnets (regional)

resource "oci_core_subnet" "lb" {
  compartment_id             = var.compartment_id
  vcn_id                     = oci_core_vcn.this.id
  display_name               = "${var.name_prefix}-lb"
  cidr_block                 = var.lb_subnet_cidr
  dns_label                  = "lb"
  prohibit_public_ip_on_vnic = false
  route_table_id             = oci_core_route_table.public.id
  security_list_ids          = [oci_core_security_list.empty.id]
  freeform_tags              = var.tags
}

resource "oci_core_subnet" "app" {
  compartment_id             = var.compartment_id
  vcn_id                     = oci_core_vcn.this.id
  display_name               = "${var.name_prefix}-app"
  cidr_block                 = var.app_subnet_cidr
  dns_label                  = "app"
  prohibit_public_ip_on_vnic = true
  route_table_id             = oci_core_route_table.app.id
  security_list_ids          = [oci_core_security_list.empty.id]
  freeform_tags              = var.tags
}

resource "oci_core_subnet" "data" {
  compartment_id             = var.compartment_id
  vcn_id                     = oci_core_vcn.this.id
  display_name               = "${var.name_prefix}-data"
  cidr_block                 = var.data_subnet_cidr
  dns_label                  = "data"
  prohibit_public_ip_on_vnic = true
  route_table_id             = oci_core_route_table.data.id
  security_list_ids          = [oci_core_security_list.empty.id]
  freeform_tags              = var.tags
}

# ---------------------------------------------------------------- bastion

# OCI Bastion (standard). Operators open port-forwarding sessions to a VM's port 22 from the
# allowed client CIDRs; the VMs never get a public IP. The bastion's private endpoint sits in the
# app subnet and is the only source allowed to reach port 22 (NSG rules below).
resource "oci_bastion_bastion" "this" {
  compartment_id = var.compartment_id
  bastion_type   = "STANDARD"
  # Dynamic port forwarding (SOCKS5) sessions need the bastion's DNS proxy.
  dns_proxy_status             = "ENABLED"
  name                         = replace("${var.name_prefix}-bastion", "-", "")
  target_subnet_id             = oci_core_subnet.app.id
  client_cidr_block_allow_list = var.bastion_client_cidrs
  max_session_ttl_in_seconds   = var.bastion_max_session_ttl_seconds
  freeform_tags                = var.tags
}

# ---------------------------------------------------------------- network security groups

resource "oci_core_network_security_group" "this" {
  for_each = toset(["lb", "app", "worker", "db"])

  compartment_id = var.compartment_id
  vcn_id         = oci_core_vcn.this.id
  display_name   = "${var.name_prefix}-${each.key}"
  freeform_tags  = var.tags
}

locals {
  nsg = { for k, v in oci_core_network_security_group.this : k => v.id }

  bastion_cidr = "${oci_bastion_bastion.this.private_endpoint_ip_address}/32"

  # TCP ingress rules: target NSG, source (CIDR or NSG id), source type, port, description.
  ingress_from_cidrs = merge(
    { for i, cidr in var.lb_ingress_cidrs : "lb_https_${i}" => {
      nsg = "lb", source = cidr, source_type = "CIDR_BLOCK", port = 443, description = "HTTPS from clients"
    } },
    { for i, cidr in var.lb_ingress_cidrs : "lb_http_${i}" => {
      nsg = "lb", source = cidr, source_type = "CIDR_BLOCK", port = 80, description = "HTTP from clients (redirected to HTTPS)"
    } },
  )

  ingress_rules = merge(local.ingress_from_cidrs, {
    app_http_from_lb = {
      nsg         = "app", source = local.nsg["lb"], source_type = "NETWORK_SECURITY_GROUP", port = 80
      description = "HTTP to Caddy from the load balancer (traffic and health checks)"
    }
    app_keycloak_cluster = {
      nsg         = "app", source = local.nsg["app"], source_type = "NETWORK_SECURITY_GROUP", port = 7800
      description = "Keycloak cluster transport (JGroups) between app VMs"
    }
    app_keycloak_fd = {
      nsg         = "app", source = local.nsg["app"], source_type = "NETWORK_SECURITY_GROUP", port = 57800
      description = "Keycloak cluster failure detection between app VMs"
    }
    app_keycloak_from_worker = {
      nsg         = "app", source = local.nsg["worker"], source_type = "NETWORK_SECURITY_GROUP", port = 8180
      description = "Keycloak user directory from worker VMs"
    }
    app_ssh_bastion = {
      nsg         = "app", source = local.bastion_cidr, source_type = "CIDR_BLOCK", port = 22
      description = "SSH from the OCI Bastion private endpoint only"
    }
    worker_ssh_bastion = {
      nsg         = "worker", source = local.bastion_cidr, source_type = "CIDR_BLOCK", port = 22
      description = "SSH from the OCI Bastion private endpoint only"
    }
    db_from_app = {
      nsg         = "db", source = local.nsg["app"], source_type = "NETWORK_SECURITY_GROUP", port = 5432
      description = "PostgreSQL from app VMs"
    }
    db_from_worker = {
      nsg         = "db", source = local.nsg["worker"], source_type = "NETWORK_SECURITY_GROUP", port = 5432
      description = "PostgreSQL from worker VMs"
    }
  })
}

resource "oci_core_network_security_group_security_rule" "ingress" {
  for_each = local.ingress_rules

  network_security_group_id = local.nsg[each.value.nsg]
  direction                 = "INGRESS"
  protocol                  = "6"
  source                    = each.value.source
  source_type               = each.value.source_type
  stateless                 = false
  description               = each.value.description

  tcp_options {
    destination_port_range {
      min = each.value.port
      max = each.value.port
    }
  }
}

# The load balancer may only open connections to the app VMs' port 80.
resource "oci_core_network_security_group_security_rule" "lb_to_app" {
  network_security_group_id = local.nsg["lb"]
  direction                 = "EGRESS"
  protocol                  = "6"
  destination               = local.nsg["app"]
  destination_type          = "NETWORK_SECURITY_GROUP"
  stateless                 = false
  description               = "To Caddy on the app VMs"

  tcp_options {
    destination_port_range {
      min = 80
      max = 80
    }
  }
}

# App and worker VMs: all outbound (NAT gateway, service gateway, PostgreSQL, Keycloak peers).
resource "oci_core_network_security_group_security_rule" "vm_egress" {
  for_each = toset(["app", "worker"])

  network_security_group_id = local.nsg[each.key]
  direction                 = "EGRESS"
  protocol                  = "all"
  destination               = "0.0.0.0/0"
  destination_type          = "CIDR_BLOCK"
  stateless                 = false
  description               = "All outbound (NAT and service gateway)"
}
