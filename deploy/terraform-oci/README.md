# Project 3D AI: Terraform for a customer's Oracle Cloud (OCI) tenancy

Infrastructure for a dedicated (`BINA_EDITION=on_premise`) install in the **customer's own**
OCI tenancy. Same shape as the Huawei kit in `deploy/terraform/`: a load balancer in front of
app VMs running Docker Compose, a worker VM, managed PostgreSQL 16, Object Storage, a registry
and a vault. The run kit on the VMs is `deploy/production/` (unchanged scripts, OCI notes).

Design: `docs/specs/2026-12-04-oci-on-premise-design.md`.
**Step-by-step install: `docs/operations/oci-customer-install.md`.**

```
deploy/terraform-oci/
  modules/
    network/   VCN, public LB subnet, private app and data subnets, NAT + service gateways,
               NSGs (the only rules), OCI Bastion for operator SSH (no public IPs on VMs)
    compute/   app VMs + worker VM, Ubuntu 22.04 Flex, Docker + OCI CLI + manara user via cloud-init
    database/  OCI Database with PostgreSQL 16, node count (HA), daily backups, admin password from Vault
    storage/   private Object Storage bucket, versioning, old versions expire
    registry/  private OCIR repositories manara-backend and manara-frontend (immutable tags)
    vault/     vault, master key, secrets as placeholders (values set by the operator)
    edge/      flexible LB with a reserved public IP: HTTPS 443 (OCI Certificates or uploaded cert), 80 -> 443, health
               check /api/health/ready, optional WAF policy (detect-only first)
    iam/       policy for the VMs' dynamic group (read this vault's secrets, pull OCIR) and for
               Object Storage (bucket lifecycle); the customer's admin creates the dynamic
               group unless create_dynamic_group = true
  envs/
    customer-example/   copy to envs/<customer> per install
```

Region: `me-riyadh-1` by default; `me-jeddah-1` is the alternative. Provider: `oracle/oci`
(`>= 6.20.0, < 9.0.0`; pin what `terraform init` picks).

**Validated, never applied.** `terraform fmt -check -recursive` and `terraform validate`
(after `terraform init -backend=false` in `envs/customer-example`) pass with Terraform 1.9.8.
It has not been applied to a real tenancy yet; several OCI details are marked "verify in the
console" in the runbook.

## Rules

- No secret values in Terraform or in this repo. Vault secrets start as placeholders and
  `ignore_changes` keeps the operator's values. The DB admin password is read from the vault
  (`password_type = VAULT_SECRET`). TLS private keys stay in OCI Certificates or the load balancer.
- `prevent_destroy` is set on the database, the bucket and the vault key.
- Cloud-init user data holds no secrets (it is readable from the metadata service).
