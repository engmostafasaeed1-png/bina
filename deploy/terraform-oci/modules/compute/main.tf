# App VMs and worker VMs: Ubuntu 22.04 on a Flex shape, Docker and the OCI CLI via cloud-init.
# No public IPs: inbound comes through the load balancer (port 80) and the OCI Bastion (22),
# outbound through the NAT and service gateways. The VMs are spread over the availability
# domains the region has and, inside each, over the three fault domains.

data "oci_identity_availability_domains" "this" {
  compartment_id = var.tenancy_id
}

data "oci_core_images" "ubuntu" {
  compartment_id           = var.compartment_id
  operating_system         = var.image_operating_system
  operating_system_version = var.image_operating_system_version
  shape                    = var.shape
  sort_by                  = "TIMECREATED"
  sort_order               = "DESC"
  state                    = "AVAILABLE"
}

locals {
  ads      = [for ad in data.oci_identity_availability_domains.this.availability_domains : ad.name]
  image_id = var.image_id != null ? var.image_id : try(data.oci_core_images.ubuntu.images[0].id, null)

  nodes = merge(
    { for i in range(var.app_count) : format("app-%02d", i + 1) => {
      role = "app", index = i, nsg_id = var.app_nsg_id, ocpus = var.app_ocpus, memory_gb = var.app_memory_gb
    } },
    { for i in range(var.worker_count) : format("worker-%02d", i + 1) => {
      # Offset by app_count so worker-01 does not share a fault domain with app-01.
      role = "worker", index = i + var.app_count, nsg_id = var.worker_nsg_id, ocpus = var.worker_ocpus, memory_gb = var.worker_memory_gb
    } },
  )
}

resource "oci_core_instance" "this" {
  for_each = local.nodes

  compartment_id = var.compartment_id
  display_name   = "${var.name_prefix}-${each.key}"
  # Single-AD regions (check yours) get every VM in AD-1, spread over fault domains instead.
  availability_domain = local.ads[each.value.index % length(local.ads)]
  fault_domain        = "FAULT-DOMAIN-${(each.value.index % 3) + 1}"
  shape               = var.shape

  shape_config {
    ocpus         = each.value.ocpus
    memory_in_gbs = each.value.memory_gb
  }

  source_details {
    source_type             = "image"
    source_id               = local.image_id
    boot_volume_size_in_gbs = var.boot_volume_size_gb
  }

  create_vnic_details {
    subnet_id        = var.subnet_id
    assign_public_ip = false
    nsg_ids          = [each.value.nsg_id]
    hostname_label   = replace(each.key, "-", "")
  }

  # The Bastion plugin of the Oracle Cloud Agent is needed only for "managed SSH" sessions;
  # port-forwarding sessions (what the runbook uses) work without it.
  agent_config {
    plugins_config {
      name          = "Bastion"
      desired_state = "ENABLED"
    }
  }

  metadata = {
    ssh_authorized_keys = var.ssh_public_key
    # No secrets here: user data is readable from the instance metadata service.
    user_data = base64encode(templatefile("${path.module}/cloud-init.yaml.tftpl", {
      app_dir        = var.app_dir
      role           = each.value.role
      ssh_public_key = var.ssh_public_key
    }))
  }

  freeform_tags = merge(var.tags, { role = each.value.role })

  lifecycle {
    # A newer platform image or edited cloud-init must not replace running VMs; roll VMs deliberately.
    ignore_changes = [source_details[0].source_id, metadata]
  }
}
