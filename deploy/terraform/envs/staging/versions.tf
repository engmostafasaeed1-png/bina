terraform {
  required_version = ">= 1.6.0"

  required_providers {
    huaweicloud = {
      source  = "huaweicloud/huaweicloud"
      version = "~> 1.101"
    }
  }

  # OBS through the S3-compatible backend. Settings live in backend.hcl
  # (copy backend.hcl.example): terraform init -backend-config=backend.hcl
  backend "s3" {}
}

# Credentials come from HW_ACCESS_KEY / HW_SECRET_KEY in the environment.
provider "huaweicloud" {
  region = var.region
}
