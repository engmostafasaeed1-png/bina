terraform {
  # 1.6.3 or later: the S3 backend's skip_s3_checksum (backend.hcl) needs it.
  required_version = ">= 1.6.3"

  required_providers {
    oci = {
      source = "oracle/oci"
      # Pin to the version `terraform init` picks on the first run (commit .terraform.lock.hcl
      # of the customer's copy, not this example).
      version = ">= 6.20.0, < 9.0.0"
    }
  }

  # Object Storage in the customer's tenancy through its S3-compatible API. Settings live in
  # backend.hcl (copy backend.hcl.example): terraform init -backend-config=backend.hcl
  backend "s3" {}
}

# Credentials come from the OCI CLI config file (~/.oci/config, API signing key of the
# customer's Terraform user), profile var.oci_config_profile. Nothing secret in this repo.
provider "oci" {
  region              = var.region
  config_file_profile = var.oci_config_profile
}
