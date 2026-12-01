# App VMs (spread over AZs) and worker VMs, Ubuntu LTS, Docker via cloud-init.
# No public IPs: inbound comes through the ELB, outbound through the NAT gateway.

data "huaweicloud_images_image" "ubuntu" {
  name_regex  = var.image_name_regex
  visibility  = "public"
  most_recent = true
}

data "huaweicloud_compute_flavors" "app" {
  availability_zone = var.availability_zones[0]
  performance_type  = var.flavor_performance_type
  cpu_core_count    = var.app_vcpus
  memory_size       = var.app_memory_gb
}

data "huaweicloud_compute_flavors" "worker" {
  availability_zone = var.availability_zones[0]
  performance_type  = var.flavor_performance_type
  cpu_core_count    = var.worker_vcpus
  memory_size       = var.worker_memory_gb
}

locals {
  app_flavor_id    = var.app_flavor_id != null ? var.app_flavor_id : try(data.huaweicloud_compute_flavors.app.ids[0], null)
  worker_flavor_id = var.worker_flavor_id != null ? var.worker_flavor_id : try(data.huaweicloud_compute_flavors.worker.ids[0], null)
}

resource "huaweicloud_compute_instance" "app" {
  count = var.app_count

  name               = format("%s-app-%02d", var.name_prefix, count.index + 1)
  image_id           = data.huaweicloud_images_image.ubuntu.id
  flavor_id          = local.app_flavor_id
  availability_zone  = var.availability_zones[count.index % length(var.availability_zones)]
  security_group_ids = [var.app_security_group_id]
  key_pair           = var.key_pair
  agency_name        = var.agency_name
  system_disk_type   = var.system_disk_type
  system_disk_size   = var.system_disk_size

  user_data = templatefile("${path.module}/cloud-init.yaml.tftpl", {
    app_dir = var.app_dir
    role    = "app"
  })

  network {
    uuid = var.subnet_id
  }

  tags = merge(var.tags, { role = "app" })

  lifecycle {
    # A newer public image must not replace running VMs; roll VMs deliberately.
    ignore_changes = [image_id, user_data]
  }
}

resource "huaweicloud_compute_instance" "worker" {
  count = var.worker_count

  name               = format("%s-worker-%02d", var.name_prefix, count.index + 1)
  image_id           = data.huaweicloud_images_image.ubuntu.id
  flavor_id          = local.worker_flavor_id
  availability_zone  = var.availability_zones[count.index % length(var.availability_zones)]
  security_group_ids = [var.worker_security_group_id]
  key_pair           = var.key_pair
  agency_name        = var.agency_name
  system_disk_type   = var.system_disk_type
  system_disk_size   = var.system_disk_size

  user_data = templatefile("${path.module}/cloud-init.yaml.tftpl", {
    app_dir = var.app_dir
    role    = "worker"
  })

  network {
    uuid = var.subnet_id
  }

  tags = merge(var.tags, { role = "worker" })

  lifecycle {
    ignore_changes = [image_id, user_data]
  }
}
