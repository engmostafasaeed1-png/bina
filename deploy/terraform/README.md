# Project 3D AI: Terraform for Huawei Cloud (ME-Riyadh)

Infrastructure for the launch architecture in
`docs/operations/production-deployment-plan.md` (sections 3, 4.2 and 4.7):
a WAF and dedicated ELB in front of app VMs running Docker Compose, a worker VM,
RDS for PostgreSQL 16 (primary/standby), OBS buckets, an SWR registry and CSMS
secret placeholders.

```
deploy/terraform/
  modules/
    network/    VPC, subnets (elb, app, data), security groups, NAT gateway + EIP
    compute/    app VMs across AZs + worker VM, Ubuntu LTS, Docker via cloud-init
    database/   RDS for PostgreSQL 16, HA across two AZs, backups / PITR
    storage/    primary OBS bucket + copy bucket (private, versioned, encrypted)
    registry/   SWR organization
    edge/       dedicated ELB (HTTPS, HTTP->HTTPS redirect, health check), WAF, DNS record
    secrets/    CSMS secrets as named placeholders
  envs/
    staging/    1 app VM (worker runs on it), single-AZ RDS, no WAF, small sizes
    production/ 2 app VMs in 2 AZs, 1 worker VM, RDS primary/standby, WAF
```

Region: `me-east-1` is ME-Riyadh (checked against Huawei's IAM VPC-endpoint
table, which lists `com.myhuaweicloud.me-east-1.iam` for ME-Riyadh).
Provider: `huaweicloud/huaweicloud` `~> 1.101` (v1.101.0 was the latest release
on 2026-11-27).

**Not yet validated.** Terraform was not installed where this kit was written, and
`terraform init` downloads the provider, so neither `fmt` nor `validate` has run.
Run `terraform fmt -recursive -check` and `terraform validate` before the first plan.

## Prerequisites

1. A Huawei Cloud account with real-name verification, and the services confirmed
   available in ME-Riyadh: ECS, VPC/NAT, ELB (dedicated), WAF (dedicated), RDS for
   PostgreSQL 16, OBS, SWR, DNS, CSMS/KMS.
2. Terraform >= 1.6.
3. An IAM user for Terraform with programmatic access. Export its keys in the shell
   only, never in a file in this repo:

   ```sh
   export HW_ACCESS_KEY=...      # never commit, never put in tfvars
   export HW_SECRET_KEY=...
   # the OBS state backend uses the S3 protocol and reads the AWS variable names
   export AWS_ACCESS_KEY_ID="$HW_ACCESS_KEY"
   export AWS_SECRET_ACCESS_KEY="$HW_SECRET_KEY"
   ```

4. A private, versioned OBS bucket for state, created once by hand.
5. A KPS key pair for SSH per environment (console: ECS > Key Pair). The private key
   stays with the operators.
6. A VPN or fixed office range for `admin_cidrs`. The VMs have no public IP, so SSH
   needs a route into the VPC (VPN gateway, a bastion, or Direct Connect). None of
   these is created here.

## Order of apply

Staging first, then production, with the same modules.

```sh
cd envs/staging
cp backend.hcl.example backend.hcl            # fill in; git-ignored
cp terraform.tfvars.example terraform.tfvars  # fill in; git-ignored
terraform init -backend-config=backend.hcl
terraform plan -out=tfplan
terraform apply tfplan
```

Inside one environment Terraform orders resources itself. If you apply in steps
(useful the first time), use this order:

1. `-target=module.network -target=module.registry -target=module.secrets -target=module.storage`
2. `-target=module.database` (RDS HA takes 15 to 30 minutes)
3. `-target=module.compute`
4. Manual steps 1 and 2 below (certificate, DNS zone), then `module.edge`
5. A plain `terraform apply`, which should show no changes.

Check the size lookups before the first apply. `terraform plan` shows the ECS flavor,
RDS flavor, ELB L7 flavor and Ubuntu image the data sources picked. Pin them in
`terraform.tfvars` (`app_flavor_id`, `db_flavor`, `elb_l7_flavor_id`,
`image_name_regex`) so a new flavor in the catalogue cannot change them later.

## Manual steps (outside Terraform)

1. **TLS certificate.** Upload the certificate and private key in ELB > Certificates,
   then put its id in `elb_certificate_id`. Doing this by hand keeps the private key
   out of Terraform state.
2. **Domain.** Register the `.sa` domain and delegate it to Huawei DNS (create the
   public zone, then set `dns_zone_id`), or leave `dns_zone_id = null` and add an A
   record for the `elb_public_ip` output at your DNS provider.
3. **RDS root password.** Leave `db_root_password` null, then reset the root password
   in the RDS console after creation and store it in the `db-root-password` CSMS
   secret. If you do pass it (`TF_VAR_db_root_password`), it is stored in state.
4. **pgvector and roles, as RDS root, once per database:**

   ```sql
   CREATE DATABASE bina;
   CREATE DATABASE keycloak;
   \c bina
   SELECT control_extension('create', 'vector');
   ```

   Then create the `bina` (owner), `bina_app` and `bina_submission` roles described in
   section 4.3 of the plan. Migration 0001 needs its managed-DB path, because
   `CREATE EXTENSION vector` is not allowed for non-root users on Huawei RDS.
5. **CSMS secret values.** The `secrets` module creates each secret with the value
   `PLACEHOLDER-set-outside-terraform`. Set the real value as a new secret version in
   the console or through KooCLI / the CSMS API. Terraform ignores later changes to
   the value.
6. **SWR login for CI.** Create a long-term login command or an IAM user limited to
   SWR for the release pipeline, and store it in the CI secret store.
7. **Daily bucket copy.** See "Backups" below.
8. **WAF.** Check in the WAF console that the domain shows as protected in ELB mode.
   Set protection rules to log-only for the first week, then block.

## Backups (plan section 4.7)

- **RDS.** Automated daily backups in the `23:00-00:00` UTC window (02:00 to 03:00
  Riyadh) with point-in-time recovery for `db_backup_keep_days` (default 14) days,
  plus a synchronous or asynchronous standby in a second AZ in production
  (`ha_replication_mode`, default `async`).
- **OBS.** Versioning on both buckets. Old versions expire after 90 days in the
  primary bucket and 30 days in the copy bucket. Incomplete uploads are removed
  after 7 days.
- **Daily copy and cross-region replication.** ME-Riyadh is the only Huawei Cloud
  region in Saudi Arabia, so cross-region replication would take files out of the
  Kingdom (a PDPL question). The provider docs checked for this kit also showed no
  `huaweicloud` OBS replication resource. The copy bucket is therefore in the same
  region with `multi_az` on, and the daily copy is a scheduled job: `obsutil sync`
  (or `rclone sync`) on the worker VM through a cron entry, or an OBS Data
  Replication Service task set up in the console. That job is not part of this
  Terraform.
- **Restore drill.** Run it on staging before go-live, then every quarter.

## Security notes

- Security groups have their default rules removed. Only these flows are open:
  - ELB subnet to app VMs on port 80;
  - app and worker groups to RDS on port 5432;
  - `admin_cidrs` to the VMs on SSH;
  - outbound from the VMs through the NAT gateway.
- RDS has no EIP and sits in a subnet without an SNAT rule.
- Put `elb_cidr_for_trusted_proxies` (the ELB subnet) in `BINA_TRUSTED_PROXIES` on the
  app VMs.
- `prevent_destroy` is set on RDS and the OBS buckets. To tear staging down, remove
  it temporarily.
- Cloud-init user data contains no secrets (anyone on the VM can read it from the
  metadata service). Containers get their secrets from CSMS at deploy time.

## Cost drivers (largest first, production)

1. **Dedicated WAF engine.** A fixed monthly price. Staging has none.
2. **RDS PostgreSQL HA**, 4 vCPU / 16 GB, 200 GB CLOUDSSD. It is billed as two nodes,
   plus backup storage beyond the free quota.
3. **ECS.** 2 app VMs + 1 worker at 4 vCPU / 8 GB, each with a 100 GB GPSSD system disk.
4. **Dedicated ELB.** The L7 flavor (capacity units) and the EIP bandwidth, billed by
   traffic.
5. **NAT gateway** (small) and its EIP, billed by traffic.
6. **OBS** storage, including old versions and the full second copy, and requests.
7. **SWR** storage, **DNS**, and **CSMS** (a small per-secret, per-month charge).

All resources here are pay-per-use. For production, move ECS, RDS and WAF to yearly
or monthly packages once sizes settle; that usually cuts their cost substantially.
