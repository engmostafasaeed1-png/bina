# Private SWR organization for the release images (api, frontend, worker, cli).
# Repositories are created on first push. Robot/temporary login credentials for
# CI are created outside Terraform (see README).

resource "huaweicloud_swr_organization" "this" {
  name = var.organization_name
}
