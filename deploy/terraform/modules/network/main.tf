# VPC, three subnets, security groups and NAT egress.
#
# Subnet ids: the provider exports two ids per subnet.
#   id              -> ECS network uuid, RDS subnet_id, NAT gateway/SNAT subnet_id, WAF subnet_id
#   ipv4_subnet_id  -> ELB ipv4_subnet_id and ELB member subnet_id

resource "huaweicloud_vpc" "this" {
  name = "${var.name_prefix}-vpc"
  cidr = var.vpc_cidr
  tags = var.tags
}

resource "huaweicloud_vpc_subnet" "elb" {
  name       = "${var.name_prefix}-elb"
  vpc_id     = huaweicloud_vpc.this.id
  cidr       = var.elb_subnet_cidr
  gateway_ip = cidrhost(var.elb_subnet_cidr, 1)
  tags       = var.tags
}

resource "huaweicloud_vpc_subnet" "app" {
  name       = "${var.name_prefix}-app"
  vpc_id     = huaweicloud_vpc.this.id
  cidr       = var.app_subnet_cidr
  gateway_ip = cidrhost(var.app_subnet_cidr, 1)
  tags       = var.tags
}

resource "huaweicloud_vpc_subnet" "data" {
  name       = "${var.name_prefix}-data"
  vpc_id     = huaweicloud_vpc.this.id
  cidr       = var.data_subnet_cidr
  gateway_ip = cidrhost(var.data_subnet_cidr, 1)
  tags       = var.tags
}

# ---------------------------------------------------------------- security groups
# Default rules (allow all from the same group, allow all egress) are removed so
# every allowed flow is written below.

resource "huaweicloud_networking_secgroup" "app" {
  name                 = "${var.name_prefix}-app"
  description          = "App VMs: 80 from the ELB subnet, Keycloak 7800/57800 between app VMs and 8180 from workers, SSH from admin CIDRs"
  delete_default_rules = true
}

resource "huaweicloud_networking_secgroup" "worker" {
  name                 = "${var.name_prefix}-worker"
  description          = "Worker VMs: no inbound except SSH from admin CIDRs"
  delete_default_rules = true
}

resource "huaweicloud_networking_secgroup" "db" {
  name                 = "${var.name_prefix}-db"
  description          = "RDS: 5432 from app and worker groups only"
  delete_default_rules = true
}

resource "huaweicloud_networking_secgroup" "waf" {
  name                 = "${var.name_prefix}-waf"
  description          = "Dedicated WAF engines in ELB mode"
  delete_default_rules = true
}

# App: HTTP from the dedicated ELB. A dedicated ELB reaches backends (traffic and
# health checks) from addresses in its own subnet, so the ELB subnet CIDR is the source.
resource "huaweicloud_networking_secgroup_rule" "app_http_from_elb" {
  security_group_id = huaweicloud_networking_secgroup.app.id
  direction         = "ingress"
  ethertype         = "IPv4"
  protocol          = "tcp"
  ports             = "80"
  remote_ip_prefix  = var.elb_subnet_cidr
  description       = "HTTP from ELB subnet"
}

# Keycloak clustering (JGroups over JDBC_PING): each app VM's Keycloak talks to the other's
# on 7800 (cluster transport) and 57800 (failure detection). App VMs only.
resource "huaweicloud_networking_secgroup_rule" "app_keycloak_cluster" {
  security_group_id = huaweicloud_networking_secgroup.app.id
  direction         = "ingress"
  ethertype         = "IPv4"
  protocol          = "tcp"
  ports             = "7800,57800"
  remote_group_id   = huaweicloud_networking_secgroup.app.id
  description       = "Keycloak cluster (JGroups) between app VMs"
}

# The worker's Keycloak directory calls (token endpoint, realm admin API) reach the app
# VMs' Keycloak on 8180. Workers and app VMs share a subnet, so only the group tells them apart.
resource "huaweicloud_networking_secgroup_rule" "app_keycloak_from_worker" {
  security_group_id = huaweicloud_networking_secgroup.app.id
  direction         = "ingress"
  ethertype         = "IPv4"
  protocol          = "tcp"
  ports             = "8180"
  remote_group_id   = huaweicloud_networking_secgroup.worker.id
  description       = "Keycloak from worker VMs"
}

resource "huaweicloud_networking_secgroup_rule" "app_ssh_admin" {
  for_each = toset(var.admin_cidrs)

  security_group_id = huaweicloud_networking_secgroup.app.id
  direction         = "ingress"
  ethertype         = "IPv4"
  protocol          = "tcp"
  ports             = "22"
  remote_ip_prefix  = each.value
  description       = "SSH from admin CIDR"
}

resource "huaweicloud_networking_secgroup_rule" "worker_ssh_admin" {
  for_each = toset(var.admin_cidrs)

  security_group_id = huaweicloud_networking_secgroup.worker.id
  direction         = "ingress"
  ethertype         = "IPv4"
  protocol          = "tcp"
  ports             = "22"
  remote_ip_prefix  = each.value
  description       = "SSH from admin CIDR"
}

# App and worker need outbound HTTPS (registry, AI API, OBS, apt) and PostgreSQL to RDS.
resource "huaweicloud_networking_secgroup_rule" "app_egress" {
  security_group_id = huaweicloud_networking_secgroup.app.id
  direction         = "egress"
  ethertype         = "IPv4"
  remote_ip_prefix  = "0.0.0.0/0"
  description       = "All outbound (via NAT)"
}

resource "huaweicloud_networking_secgroup_rule" "worker_egress" {
  security_group_id = huaweicloud_networking_secgroup.worker.id
  direction         = "egress"
  ethertype         = "IPv4"
  remote_ip_prefix  = "0.0.0.0/0"
  description       = "All outbound (via NAT)"
}

resource "huaweicloud_networking_secgroup_rule" "db_from_app" {
  security_group_id = huaweicloud_networking_secgroup.db.id
  direction         = "ingress"
  ethertype         = "IPv4"
  protocol          = "tcp"
  ports             = "5432"
  remote_group_id   = huaweicloud_networking_secgroup.app.id
  description       = "PostgreSQL from app VMs"
}

resource "huaweicloud_networking_secgroup_rule" "db_from_worker" {
  security_group_id = huaweicloud_networking_secgroup.db.id
  direction         = "ingress"
  ethertype         = "IPv4"
  protocol          = "tcp"
  ports             = "5432"
  remote_group_id   = huaweicloud_networking_secgroup.worker.id
  description       = "PostgreSQL from worker VMs"
}

# WAF engines (ELB mode) receive traffic copies from the ELB. Confirm the exact
# ports against the WAF console's "ELB mode" guide before go-live.
resource "huaweicloud_networking_secgroup_rule" "waf_from_elb" {
  security_group_id = huaweicloud_networking_secgroup.waf.id
  direction         = "ingress"
  ethertype         = "IPv4"
  protocol          = "tcp"
  ports             = "80,443"
  remote_ip_prefix  = var.elb_subnet_cidr
  description       = "Traffic from ELB subnet"
}

resource "huaweicloud_networking_secgroup_rule" "waf_egress" {
  security_group_id = huaweicloud_networking_secgroup.waf.id
  direction         = "egress"
  ethertype         = "IPv4"
  remote_ip_prefix  = "0.0.0.0/0"
  description       = "WAF engine outbound (management, rule updates)"
}

# ---------------------------------------------------------------- NAT egress
# The VMs have no public IP. They reach the internet through one SNAT rule on
# the app subnet. The data subnet has no SNAT rule.

resource "huaweicloud_vpc_eip" "nat" {
  publicip {
    type = "5_bgp"
  }

  bandwidth {
    share_type  = "PER"
    name        = "${var.name_prefix}-nat"
    size        = var.nat_bandwidth_mbps
    charge_mode = "traffic"
  }

  tags = var.tags
}

resource "huaweicloud_nat_gateway" "this" {
  name        = "${var.name_prefix}-nat"
  description = "Egress for app and worker VMs"
  spec        = var.nat_spec
  vpc_id      = huaweicloud_vpc.this.id
  subnet_id   = huaweicloud_vpc_subnet.app.id
}

resource "huaweicloud_nat_snat_rule" "app" {
  nat_gateway_id = huaweicloud_nat_gateway.this.id
  floating_ip_id = huaweicloud_vpc_eip.nat.id
  subnet_id      = huaweicloud_vpc_subnet.app.id
}
