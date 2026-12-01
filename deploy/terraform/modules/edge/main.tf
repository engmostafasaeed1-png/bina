# Dedicated ELB: HTTPS listener (certificate by id), HTTP listener redirecting to
# HTTPS, backend pool of the app VMs on port 80, health check on
# /api/health/ready. Optional dedicated WAF in ELB mode, and the DNS A record.

data "huaweicloud_elb_flavors" "l7" {
  type = "L7"
}

resource "huaweicloud_elb_loadbalancer" "this" {
  name              = "${var.name_prefix}-elb"
  description       = "Public entry point for Project 3D AI"
  vpc_id            = var.vpc_id
  ipv4_subnet_id    = var.elb_ipv4_subnet_id
  availability_zone = var.availability_zones
  l7_flavor_id      = var.l7_flavor_id != null ? var.l7_flavor_id : try(data.huaweicloud_elb_flavors.l7.ids[0], null)

  iptype                = "5_bgp"
  bandwidth_charge_mode = "traffic"
  sharetype             = "PER"
  bandwidth_size        = var.bandwidth_mbps

  cross_vpc_backend = false

  tags = var.tags
}

resource "huaweicloud_elb_pool" "app" {
  name            = "${var.name_prefix}-app"
  protocol        = "HTTP"
  lb_method       = "LEAST_CONNECTIONS"
  loadbalancer_id = huaweicloud_elb_loadbalancer.this.id
}

resource "huaweicloud_elb_monitor" "app" {
  pool_id     = huaweicloud_elb_pool.app.id
  protocol    = "HTTP"
  url_path    = var.health_check_path
  domain_name = var.app_domain
  port        = 80
  interval    = var.health_check_interval
  timeout     = var.health_check_timeout
  max_retries = 3
  status_code = "200"
  http_method = "GET"
}

resource "huaweicloud_elb_member" "app" {
  count = length(var.app_private_ips)

  pool_id       = huaweicloud_elb_pool.app.id
  address       = var.app_private_ips[count.index]
  protocol_port = 80
  subnet_id     = var.member_ipv4_subnet_id
  weight        = 1
}

resource "huaweicloud_elb_listener" "https" {
  name               = "${var.name_prefix}-https"
  protocol           = "HTTPS"
  protocol_port      = 443
  loadbalancer_id    = huaweicloud_elb_loadbalancer.this.id
  default_pool_id    = huaweicloud_elb_pool.app.id
  server_certificate = var.certificate_id
  http2_enable       = true

  # TLS 1.2 and later only (plan 4.8). The provider's default is tls-1-0, which still
  # accepts TLS 1.0/1.1. Stricter options: tls-1-2-strict, tls-1-2-strict-no-cbc.
  tls_ciphers_policy = "tls-1-2"

  # Timeouts, in seconds. The SSE stream and long cited answers need more than the 60 s
  # defaults. idle_timeout may go to 4000; request and response timeouts are capped at
  # 300 by the provider and the ELB API, so no single request may wait longer than 300 s
  # for its first byte (streams are held open by their events; Caddy flushes them at once).
  idle_timeout     = 600
  request_timeout  = 300
  response_timeout = 300
}

resource "huaweicloud_elb_listener" "http" {
  name            = "${var.name_prefix}-http"
  protocol        = "HTTP"
  protocol_port   = 80
  loadbalancer_id = huaweicloud_elb_loadbalancer.this.id
}

resource "huaweicloud_elb_l7policy" "http_to_https" {
  name                 = "${var.name_prefix}-http-to-https"
  description          = "Redirect every HTTP request to the HTTPS listener"
  action               = "REDIRECT_TO_LISTENER"
  listener_id          = huaweicloud_elb_listener.http.id
  redirect_listener_id = huaweicloud_elb_listener.https.id
}

# ---------------------------------------------------------------- WAF (ELB mode)
# A dedicated WAF engine plus a protected domain in "elb-shared" mode, bound to
# the load balancer above. In ELB mode the TLS certificate stays on the ELB.

resource "huaweicloud_waf_dedicated_instance" "this" {
  count = var.enable_waf ? 1 : 0

  name               = "${var.name_prefix}-waf"
  available_zone     = var.availability_zones[0]
  specification_code = var.waf_specification_code
  ecs_flavor         = var.waf_ecs_flavor
  vpc_id             = var.vpc_id
  subnet_id          = var.waf_subnet_id
  security_group     = [var.waf_security_group_id]
}

resource "huaweicloud_waf_dedicated_domain" "this" {
  count = var.enable_waf ? 1 : 0

  domain          = var.app_domain
  mode            = "elb-shared"
  loadbalancer_id = huaweicloud_elb_loadbalancer.this.id
  # Port of the protected listener. The provider example uses 0; set to 443 for
  # the HTTPS listener and confirm in the WAF console after the first apply.
  protocol_port  = 443
  website_name   = "${var.name_prefix}-app"
  proxy          = true
  protect_status = 1

  depends_on = [huaweicloud_waf_dedicated_instance.this, huaweicloud_elb_listener.https]

  lifecycle {
    ignore_changes = [proxy]
  }
}

# ---------------------------------------------------------------- DNS

resource "huaweicloud_dns_recordset" "app" {
  count = var.dns_zone_id == null ? 0 : 1

  zone_id     = var.dns_zone_id
  name        = "${var.app_domain}."
  type        = "A"
  ttl         = 300
  records     = [huaweicloud_elb_loadbalancer.this.ipv4_eip]
  description = "Project 3D AI app -> dedicated ELB"
}
