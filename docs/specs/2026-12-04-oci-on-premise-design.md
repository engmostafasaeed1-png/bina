# Deploying Project 3D AI in a customer's own Oracle Cloud (OCI) tenancy

Date: 2026-12-04 · Status: decided by the owner in chat (the "Owner decisions" below); the other choices are marked as our calls

## Why

The first customer will run Project 3D AI in **their own OCI tenancy**, not on our shared SaaS. They keep the cloud account, the data and the bill. We install the platform, upgrade it, and support it. The Huawei Cloud kit (`deploy/terraform`, `deploy/production`) stays for our own SaaS; this adds an OCI path beside it.

## Owner decisions (2026-12-03)

- Cloud: Oracle Cloud Infrastructure, in the **customer's** tenancy.
- Edition: a dedicated install, so the app runs with `BINA_EDITION=on_premise` and the customer's tenant is created with `python -m app.licensing install` (see `docs/operations/licensing.md`).
- The claims review (plan 10) is finished before go-live.

## Approaches considered

1. **VMs + Docker Compose + OCI managed services (chosen, our call).** This is the same shape as the Huawei kit: 2 app VMs and 1 worker VM behind an OCI Flexible Load Balancer, with OCI Database with PostgreSQL, Object Storage (through its S3-compatible API), OCI Registry (OCIR) and OCI Vault. The run kit (`deploy/production`: compose files, `node.sh`, `deploy.sh`, migrations, smoke test, rollback) is reused unchanged where it is cloud-neutral. It is the fastest path, because the kit is already tested.
2. **One all-in-one VM (the laptop kit).** This is cheapest, but it has no high availability, keeps the database on the VM and leaves backups to us. It is fine for a pilot, not for a paying customer's production.
3. **OKE (Kubernetes).** Needs Helm charts that do not exist yet. Weeks more work for one customer.

## Design

- **Terraform:** `deploy/terraform-oci/` uses the `oracle/oci` provider, with modules `network`, `compute`, `database`, `storage`, `registry`, `vault` and `edge`. There is one environment folder per install (`envs/customer-example`), and its state goes in an Object Storage bucket in the customer's tenancy (S3-compatible backend).
  - **Network:** a VCN with a public LB subnet, a private app subnet and a private data subnet. The private subnets reach the internet through a NAT gateway and OCI services (OCIR, Object Storage, Vault) through a service gateway. Network security groups allow:
    - LB→app on 80;
    - app↔app on the Keycloak cluster ports;
    - app/worker→DB on 5432.
    
    Operators come in through the OCI Bastion service, so the VMs have no public SSH.
  - **Compute:** Ubuntu 22.04 on a Flex shape (OCPUs and memory are variables), spread across availability or fault domains. Cloud-init installs Docker as in the Huawei template, plus the OCI CLI to read secrets. An instance principal (dynamic group plus policy) lets the VMs read only this install's Vault secrets and pull from OCIR.
  - **Database:** OCI Database with PostgreSQL 16, with a shape variable, an HA option (a variable node count), and automatic backups with a retention variable. pgvector is enabled with `CREATE EXTENSION vector` by the admin user. **Check in the customer's console before go-live.**
  - **Storage:** a private Object Storage bucket with versioning on. The app reaches it through the S3-compatible endpoint `https://<namespace>.compat.objectstorage.<region>.oraclecloud.com`, using **path-style** addressing (`BINA_S3_ADDRESSING_STYLE=path`) and a customer secret key.
  - **Edge:** a Flexible Load Balancer that serves HTTPS on 443 with the customer's certificate and passes HTTP to Caddy on 80, plus an optional OCI WAF policy. The health check is `/health/ready` if it exists, otherwise `/health`.
  - **Registry:** an OCIR repository in the customer's tenancy. We push the release images there, and the VMs pull with their instance principal or an auth token.
  - **Vault:** an OCI Vault and key. The four env files (`app`, `worker`, `migrate`, `node`) are stored as secrets, as with CSMS on Huawei.
- **Run kit:** `deploy/production` gains OCI notes, not a fork:
  - `env/*.env.example` show the OCI values next to the Huawei ones;
  - `db/oci-init.sql` is the role and database setup for OCI PostgreSQL, adapted from `rds-init.sql` (no `control_extension`);
  - a script fetches the env files from OCI Vault (`scripts/oci-fetch-env.sh`).
- **Runbook:** `docs/operations/oci-customer-install.md`. It has:
  - a checklist of what the customer gives us: tenancy and compartment, region, an IAM user or group with the needed policies, domain and certificate, SMTP, and the AI key or decision;
  - the steps: Terraform, DB init, secrets, first deploy, `licensing install`, licence upload, smoke test;
  - upgrades, backups and restore, and the handover.

## Left to the builder

- Shape and size defaults: start small (app 2 OCPU/16 GB ×2, worker 2 OCPU/16 GB ×1, DB 2 OCPU/32 GB).
- Whether WAF is on by default (our call: a variable, default on).
- `terraform validate` and `fmt` must pass. No real apply happens without the customer's account.

## Not in scope now

- OKE/Helm.
- Moving our own SaaS off Huawei.
- OCI Generative AI as a model provider: the any-LLM gateway can add it later.
