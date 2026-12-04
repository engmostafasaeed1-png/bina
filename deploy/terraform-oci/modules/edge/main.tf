# Flexible Load Balancer (public): HTTPS listener on 443 with the customer's certificate, an
# HTTP listener on 80 that redirects to HTTPS, and a backend set of the app VMs' port 80 (Caddy)
# with an HTTP health check on /api/health/ready. Optional OCI WAF policy on the load balancer.
#
# Certificate, two ways (neither puts a private key into Terraform state):
#   certificate_ocid      a certificate imported into OCI Certificates (recommended; renewals
#                         are a new version there, the listener follows)
#   lb_certificate_name   a certificate uploaded to this load balancer by hand (console)

# A reserved public IP: recreating the load balancer keeps the address, so the DNS A record stays.
resource "oci_core_public_ip" "lb" {
  compartment_id = var.compartment_id
  display_name   = "${var.name_prefix}-lb-ip"
  lifetime       = "RESERVED"
  freeform_tags  = var.tags

  lifecycle {
    prevent_destroy = true
    # The load balancer attaches the address; Terraform must not detach it.
    ignore_changes = [private_ip_id]
  }
}

resource "oci_load_balancer_load_balancer" "this" {
  compartment_id             = var.compartment_id
  display_name               = "${var.name_prefix}-lb"
  shape                      = "flexible"
  subnet_ids                 = [var.lb_subnet_id]
  is_private                 = false
  network_security_group_ids = [var.lb_nsg_id]
  freeform_tags              = var.tags

  reserved_ips {
    id = oci_core_public_ip.lb.id
  }

  shape_details {
    minimum_bandwidth_in_mbps = var.min_bandwidth_mbps
    maximum_bandwidth_in_mbps = var.max_bandwidth_mbps
  }
}

resource "oci_load_balancer_backend_set" "app" {
  load_balancer_id = oci_load_balancer_load_balancer.this.id
  name             = "app"
  policy           = "LEAST_CONNECTIONS"

  health_checker {
    protocol          = "HTTP"
    port              = 80
    url_path          = var.health_check_path
    return_code       = 200
    interval_ms       = var.health_check_interval_ms
    timeout_in_millis = var.health_check_timeout_ms
    retries           = 3
  }
}

resource "oci_load_balancer_backend" "app" {
  count = length(var.app_private_ips)

  load_balancer_id = oci_load_balancer_load_balancer.this.id
  backendset_name  = oci_load_balancer_backend_set.app.name
  ip_address       = var.app_private_ips[count.index]
  port             = 80
  weight           = 1
}

resource "oci_load_balancer_listener" "https" {
  load_balancer_id         = oci_load_balancer_load_balancer.this.id
  name                     = "https"
  default_backend_set_name = oci_load_balancer_backend_set.app.name
  port                     = 443
  protocol                 = "HTTP"

  ssl_configuration {
    certificate_ids         = var.certificate_ocid != null ? [var.certificate_ocid] : null
    certificate_name        = var.certificate_ocid != null ? null : var.lb_certificate_name
    protocols               = ["TLSv1.2", "TLSv1.3"]
    cipher_suite_name       = var.cipher_suite_name
    server_order_preference = "ENABLED"
    verify_peer_certificate = false
  }

  # The SSE stream and long cited answers outlive the 60 s default. Caddy flushes events at once.
  connection_configuration {
    idle_timeout_in_seconds = var.idle_timeout_seconds
  }

  lifecycle {
    precondition {
      condition     = var.certificate_ocid != null || var.lb_certificate_name != null
      error_message = "Give certificate_ocid (OCI Certificates) or lb_certificate_name (uploaded to the load balancer)."
    }
  }
}

resource "oci_load_balancer_rule_set" "https_redirect" {
  load_balancer_id = oci_load_balancer_load_balancer.this.id
  name             = "https_redirect"

  items {
    action = "REDIRECT"

    conditions {
      attribute_name  = "PATH"
      attribute_value = "/"
      operator        = "FORCE_LONGEST_PREFIX_MATCH"
    }

    redirect_uri {
      protocol = "HTTPS"
      host     = "{host}"
      port     = 443
      path     = "{path}"
      query    = "{query}"
    }

    response_code = 301
  }
}

resource "oci_load_balancer_listener" "http" {
  load_balancer_id         = oci_load_balancer_load_balancer.this.id
  name                     = "http"
  default_backend_set_name = oci_load_balancer_backend_set.app.name
  port                     = 80
  protocol                 = "HTTP"
  rule_set_names           = [oci_load_balancer_rule_set.https_redirect.name]
}

# ---------------------------------------------------------------- WAF (optional, default on)
# Starts in detect-only mode (waf_block = false): matches are logged, nothing is blocked. Review
# the logs for a week, then set waf_block = true. Protection capability keys are listed in the
# console (WAF > Policies > Protections); check the defaults below there.

locals {
  waf_action = var.waf_block ? "block" : "detect"
}

resource "oci_waf_web_app_firewall_policy" "this" {
  count = var.enable_waf ? 1 : 0

  compartment_id = var.compartment_id
  display_name   = "${var.name_prefix}-waf-policy"
  freeform_tags  = var.tags

  actions {
    name = "allow"
    type = "ALLOW"
  }

  actions {
    name = "detect"
    type = "CHECK"
  }

  actions {
    name = "block"
    type = "RETURN_HTTP_RESPONSE"
    code = 403

    body {
      type = "STATIC_TEXT"
      text = "Request blocked."
    }
  }

  request_protection {
    # Uploads (contracts, drawings) are large: inspect only the first part of the body.
    body_inspection_size_limit_in_bytes = var.waf_body_inspection_limit_bytes

    rules {
      name                       = "owasp-core"
      type                       = "PROTECTION"
      action_name                = local.waf_action
      is_body_inspection_enabled = true

      dynamic "protection_capabilities" {
        for_each = var.waf_protection_capability_keys
        content {
          key     = protection_capabilities.value
          version = 1
        }
      }
    }
  }
}

resource "oci_waf_web_app_firewall" "this" {
  count = var.enable_waf ? 1 : 0

  compartment_id             = var.compartment_id
  display_name               = "${var.name_prefix}-waf"
  backend_type               = "LOAD_BALANCER"
  load_balancer_id           = oci_load_balancer_load_balancer.this.id
  web_app_firewall_policy_id = oci_waf_web_app_firewall_policy.this[0].id
  freeform_tags              = var.tags
}
