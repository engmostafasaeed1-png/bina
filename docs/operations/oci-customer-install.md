# Installing Project 3D AI in a customer's Oracle Cloud (OCI) tenancy

Date: 2026-12-04 · Design: `docs/specs/2026-12-04-oci-on-premise-design.md`

This runbook installs a dedicated copy of Project 3D AI in the **customer's own** OCI tenancy. The customer keeps the cloud account, the data and the bill. We install, upgrade and support it. The app runs as `BINA_EDITION=on_premise`.

The shape is the same as our Huawei SaaS:

```
Internet ─► OCI WAF ─► Flexible Load Balancer (HTTPS 443, customer's certificate; 80 redirects)
                         │ plain HTTP inside the VCN, port 80 of each app VM
                         ├─► app VM 1 ┐  Caddy · frontend · api · Keycloak (clustered)
                         └─► app VM 2 ┘
                             worker VM
                             OCI Database with PostgreSQL 16 + pgvector · Object Storage (S3 API)
                             OCIR (images) · OCI Vault (env files, passwords) · OCI Bastion (SSH)
```

The pieces:
- **Infrastructure:** `deploy/terraform-oci/` (README there).
- **Run kit on the VMs:** `deploy/production/`, the same scripts as Huawei. Read its README once; this runbook only lists what is different on OCI.

**About certainty.** The kit passes `terraform fmt -check` and `terraform validate` (Terraform 1.9.8 with the `oracle/oci` provider), but it has never been applied to a real tenancy, so `validate` proves the configuration is well formed, not that OCI accepts every value. Anything below marked **(verify in the console)** is an OCI detail we have not confirmed. Check each one in the customer's tenancy before you rely on it. The full list is at the end.

## 1. What the customer gives us

Send this checklist to the customer's cloud administrator before the install date.

| Item | Details |
|---|---|
| Tenancy | The tenancy OCID. |
| Compartment | A new compartment only for this install (for example `project3dai`), and its OCID. Everything we create goes in it. |
| Region | `me-riyadh-1` (Riyadh) by default, or `me-jeddah-1` (Jeddah). Both must stay inside Saudi Arabia for PDPL. |
| Service limits | Enough quota in that region for: 3 Flex VMs (2 OCPU, 16 GB each), one PostgreSQL DB system with 2 nodes (2 OCPU, 32 GB), one flexible load balancer, one WAF policy, one vault, one bastion. |
| Installer access | An IAM user for us (or a federated login) in a group, for example `p3dai-installers`, with the policy below. We add an API signing key to that user for Terraform and the OCI CLI. |
| Pull user | A second user (for example `p3dai-ocir-pull`) in a group with read access to the repositories only. The customer creates an **auth token** for it and gives it to us, or puts it in the vault themselves (step 5). |
| Object storage user | A third user (for example `p3dai-s3`) in a group that may only use the app's bucket. The customer creates a **Customer Secret Key** for it (step 5). The app talks to Object Storage with this key. |
| Domain | The app's host name (for example `app.customer.sa`) and someone who can add an A record. |
| Certificate | A TLS certificate for that host name, with its private key and chain. The customer imports it into **OCI Certificates** in the install compartment (Certificates > Import certificate). We only need its OCID. |
| SMTP | Host, port, user, password and the sender address, with SPF, DKIM and DMARC set on the sender domain. Invitations and notices go out through it. |
| AI decision | Which model serves the AI features and where it runs: our default (Claude through Anthropic's API, data processed outside the Kingdom, needs the customer's consent and a DPA), or a model inside the Kingdom through the any-LLM gateway. If they choose an API key, they supply it or let us add ours. |
| Operator ranges | The public IP ranges our engineers and theirs connect from. Only these may open bastion sessions. |
| Contacts | A technical contact, and who approves upgrades. |

### Policy for the installer group

The customer's administrator adds this policy at the **tenancy** level (the namespace read and the compartment list need it), with their own group and compartment names. **(verify in the console:** the resource-family names, especially `postgres-db-family` and `waf-family`, and how groups are named in an identity-domain tenancy, for example `'Default'/'p3dai-installers'`.)

```
Allow group p3dai-installers to manage virtual-network-family in compartment project3dai
Allow group p3dai-installers to manage instance-family in compartment project3dai
Allow group p3dai-installers to manage volume-family in compartment project3dai
Allow group p3dai-installers to manage load-balancers in compartment project3dai
Allow group p3dai-installers to manage waf-family in compartment project3dai
Allow group p3dai-installers to manage postgres-db-family in compartment project3dai
Allow group p3dai-installers to manage object-family in compartment project3dai
Allow group p3dai-installers to manage repos in compartment project3dai
Allow group p3dai-installers to manage vaults in compartment project3dai
Allow group p3dai-installers to manage keys in compartment project3dai
Allow group p3dai-installers to manage secret-family in compartment project3dai
Allow group p3dai-installers to manage bastion-family in compartment project3dai
Allow group p3dai-installers to use certificate-family in compartment project3dai
Allow group p3dai-installers to manage policies in compartment project3dai
Allow group p3dai-installers to read objectstorage-namespaces in tenancy
Allow group p3dai-installers to inspect compartments in tenancy
```

We do **not** ask for `manage dynamic-groups in tenancy`: it would let the installer put any instance in any dynamic group, which is a privilege escalation in the customer's tenancy. The customer's administrator creates the dynamic group of our VMs instead (step 3), and Terraform only writes the policy that uses it. (`create_dynamic_group = true` lets Terraform create it, only if the customer explicitly grants that permission.)

### Dynamic group, created by the customer's administrator

Name: `p3dai-<install_name>-vms` (or the `dynamic_group_name` variable). It must exist before the full apply in step 3, because the policy refers to it. Because the compartment holds only this install, the simplest rule is the compartment:

```
ALL {instance.compartment.id = '<install compartment OCID>'}
```

After the apply, the administrator may tighten it to exactly our VMs with the rule in the output `dynamic_group_matching_rule` (`ANY {instance.id = '...', ...}`), and must then update it whenever a VM is replaced.

Policies for the two service users:

```
Allow group p3dai-ocir-pull to read repos in compartment project3dai
Allow group p3dai-s3 to read buckets in compartment project3dai where target.bucket.name = '<bucket>'
Allow group p3dai-s3 to manage objects in compartment project3dai where target.bucket.name = '<bucket>'
```

The bucket name is `p3dai-<install_name>-files` unless `bucket_name` is set.

## 2. Prepare the operator machine

On a Linux or macOS machine (or WSL) that we control:

1. Install Terraform 1.6.3 or later, the OCI CLI, Docker and `jq`.
2. Add the installer user's API key to `~/.oci/config` under a profile named for the customer, for example `[ACME]`. The private key file stays on this machine.
3. **State bucket, once.** In the install compartment, create a private bucket with versioning on (for example `p3dai-tfstate`). Create a Customer Secret Key for the installer user (Profile > Customer secret keys). Terraform's S3 backend uses it.
4. Copy `deploy/terraform-oci/envs/customer-example` to `deploy/terraform-oci/envs/<customer>`. Fill `terraform.tfvars` and `backend.hcl` from their `.example` files. Both are git-ignored. They hold OCIDs, names and ranges only, never a secret.

## 3. Terraform

```sh
cd deploy/terraform-oci/envs/<customer>
export AWS_ACCESS_KEY_ID=...        # the installer's Customer Secret Key, for the state bucket
export AWS_SECRET_ACCESS_KEY=...    # shell only, never in a file
terraform init -backend-config=backend.hcl
terraform fmt -check -recursive ../..
terraform validate
```

Terraform 1.12 and later also has a native `oci` backend; the S3-compatible one is used here because it works on older versions too **(verify in the console** that the compatibility endpoint `https://<namespace>.compat.objectstorage.<region>.oraclecloud.com` answers for the customer's namespace).

**Apply in steps the first time:**

1. Network and vault first:

   ```sh
   terraform apply -target=module.network -target=module.vault
   ```

2. **Vault values first.** The database reads its admin password from the vault, so the secret must hold a real value before the database exists. OCI PostgreSQL most likely wants 8 to 32 characters with at least one upper-case letter, one lower-case letter, one digit and one special character **(verify in the console** the exact rule and the special characters it accepts). Generate 20 characters on a trusted machine, 16 random ones plus one of each class:

   ```sh
   pw="$(openssl rand -base64 48 | tr -dc 'A-Za-z0-9' | head -c 16)Kq7#"; printf '%s' "$pw" | wc -c   # 20
   ```

   Paste `$pw` into the console as below (do not echo it), then `unset pw`. In the console, open Vault > `p3dai-<install>-vault` > Secrets > `p3dai-<install>-db-admin-password` > Create secret version, and paste it. That is version 2, which `db_admin_password_secret_version` expects **(verify in the console** that the version number is 2, and that the PostgreSQL service can read the secret through the policy statement the `iam` module adds; if it cannot, set `db_admin_password_from_vault = false` and pass `TF_VAR_db_admin_password` once, knowing it is then stored in state).

3. **Dynamic group.** Ask the customer's administrator to create it now (section 1, "Dynamic group"); the policy in the next step refers to it.

4. Everything else:

   ```sh
   terraform plan -out=plan.tfplan      # read it: image, shapes, DB shape, LB
   terraform apply plan.tfplan
   terraform output
   ```

   The database takes the longest (often 20 minutes or more). Then pin the chosen image in `terraform.tfvars` (`image_id = <output image_id>`), so a newer Ubuntu image never replaces the VMs.

5. **DNS.** Add an A record for `app_domain` pointing at the output `lb_public_ip`. It is a reserved public IP: it survives the load balancer being recreated, and `prevent_destroy` protects it.

Check in the console after apply:
- The VMs have no public IP. The load balancer shows both app VMs; they stay **critical** until the app runs, which is expected.
- The WAF is attached to the load balancer in **detect** mode.
- The dynamic group lists the three VMs, and the policy statements are accepted **(verify in the console:** the condition `target.vault.id` on `secret-bundles`).
- The region has one or several availability domains. In a single-AD region the VMs are spread over fault domains only **(verify in the console** the number of ADs in Riyadh and Jeddah).

The outputs you need later:

| Output | Used for |
|---|---|
| `app_private_ips`, `worker_private_ips` | `MANARA_APP_HOSTS`, `MANARA_WORKER_HOSTS` |
| `db_host`, `db_port`, `db_admin_username` | `RDS_HOST` in the env files, `oci-init.sql` |
| `s3_endpoint`, `bucket_name` | `BINA_S3_ENDPOINT`, `BINA_S3_BUCKET` |
| `lb_cidr_for_trusted_proxies` | `MANARA_ELB_SUBNETS`, `MANARA_PROXY_CIDRS` |
| `ocir_registry`, `ocir_org` | `MANARA_REGISTRY`, `MANARA_ORG` |
| `vault_id`, `secret_prefix` | `MANARA_OCI_VAULT_ID`, `MANARA_OCI_SECRET_PREFIX` on the VMs |
| `bastion_id` | SSH sessions |

## 4. Reaching the VMs through the Bastion

The VMs have no public IP. Port 22 is open only to the bastion's private endpoint, and only our listed ranges can open sessions.

The simplest way for `deploy.sh`, which uses ssh to every VM, is one **dynamic port forwarding (SOCKS5)** session **(verify in the console** that the bastion offers this session type in the region; otherwise create one port-forwarding session per VM to its port 22):

```sh
oci bastion session create-session-dynamic-port-forwarding --bastion-id <bastion_id> \
  --display-name ops --session-ttl 10800 --profile ACME      # check the exact command with --help
# The session's "ssh command" in the console opens the SOCKS proxy, e.g. on 127.0.0.1:1080.
```

Then send ssh for the private range through it (`~/.ssh/config`):

```
Host 10.40.10.*
  User manara
  ProxyCommand nc -X 5 -x 127.0.0.1:1080 %h %p
```

Cloud-init has created the `manara` user (passwordless sudo, our public key), installed Docker, the OCI CLI (`/opt/oci-cli`), and created `/etc/manara` (mode 700). On each VM, check: `cloud-init status --wait`, `docker version`, `oci --version`.

OCI's Ubuntu images come with host firewall rules that reject inbound traffic except SSH. Cloud-init opens 80, 7800, 57800 and 8180 on the app VMs **(verify in the console:** after the first deploy the load balancer must show both app VMs as OK; if not, check `sudo iptables -S INPUT` on an app VM).

## 5. Secrets into the Vault

Every secret is generated fresh for this customer. None is reused from our SaaS, staging or the laptop. Generate on a trusted machine; never paste a secret into a chat, a ticket or this repo.

1. **Build the three env files** from `deploy/production/env/*.env.example`, using the commented OCI lines:
   - `BINA_EDITION=on_premise` (instead of `saas`) in `app.env`, `worker.env` and `migrate.env`;
   - `RDS_HOST` and the database URLs: output `db_host`;
   - `BINA_S3_ENDPOINT` = output `s3_endpoint`, `BINA_S3_REGION` = the region (`me-riyadh-1`), `BINA_S3_ADDRESSING_STYLE=path`, and the `p3dai-s3` user's Customer Secret Key as `BINA_S3_ACCESS_KEY` / `BINA_S3_SECRET_KEY`;
   - `MANARA_ELB_SUBNETS` = output `lb_cidr_for_trusted_proxies`, and `MANARA_PROXY_CIDRS=172.30.250.10,<that CIDR>`;
   - `MANARA_KEYCLOAK_INTERNAL_URL` in `worker.env`: `http://<app VM 1 private IP>:8180/auth`;
   - the customer's SMTP values;
   - the passwords for the `bina`, `bina_app` and `keycloak` roles, the Keycloak bootstrap admin, the client secrets, `BINA_SECRETS_KEY` and `BINA_SUBMISSION_RATE_KEY` (how to generate them: `deploy/production/README.md`, "Secrets").
   
   OCI does not guarantee that the load balancer adds `X-Forwarded-Proto` in the format Caddy expects **(verify in the console:** after the first deploy, `/config.json` and the sign-in page must show `https://` URLs; `smoke.sh` checks this).
2. **Store each file as a new version** of its secret: `p3dai-<install>-app-env`, `-worker-env`, `-migrate-env`. In the console: Vault > Secrets > the secret > Create secret version, plain text, paste the whole file. Then delete the local copies.
3. **OCIR pull token:** the `p3dai-ocir-pull` user's auth token, as a new version of `p3dai-<install>-ocir-pull-token`.
4. **Keycloak admin:** after step 8 below, the password of the named Keycloak master-realm admin goes into `p3dai-<install>-keycloak-admin-password` (for `kcadm.sh` and `keycloak-harden.sh`). The licence install uses a temporary admin instead (section 9).
5. **`BINA_SECRETS_KEY`:** besides the vault, the customer keeps an offline copy (two places). **Losing it loses every stored AI key.** It is not in any database backup.

## 6. Images into the customer's registry

Our release pipeline builds `manara-backend` and `manara-frontend`, tagged with the commit SHA. Copy the release we install into the customer's OCIR, from the operator machine:

```sh
SHA=<release sha>
SRC=<our registry>/<our org>                    # where release.yml pushes
DST=$(terraform output -raw ocir_registry)/$(terraform output -raw ocir_org)
docker login "$(terraform output -raw ocir_registry)" -u '<namespace>/<installer user>'   # password: the installer's auth token, typed at the prompt
for img in manara-backend manara-frontend; do
  docker pull "$SRC/$img:$SHA" && docker tag "$SRC/$img:$SHA" "$DST/$img:$SHA" && docker push "$DST/$img:$SHA"
done
```

The repositories have immutable tags: a pushed SHA can never be replaced.

**(verify in the console:** the registry host. `<region>.ocir.io`, for example `me-riyadh-1.ocir.io`, is used here; OCI also has short region-key hosts such as `<key>.ocir.io`. Also the user name form: `<namespace>/<user>` for the Default identity domain, other forms for federated users.)

The VMs log in to OCIR with the pull user's token. Once the kit is on the VMs (step 7.1), run on each VM:

```sh
sudo env MANARA_OCI_VAULT_ID=<vault_id> MANARA_OCI_SECRET_PREFIX=<secret_prefix> \
  MANARA_OCIR_REGISTRY=<ocir_registry> MANARA_OCIR_USERNAME='<namespace>/p3dai-ocir-pull' \
  sh /opt/manara/kit/deploy/production/scripts/oci-fetch-env.sh --docker-login
```

Docker cannot use the instance principal by itself. A token-free alternative is to fetch a short-lived OCIR bearer token with the instance principal (`oci raw-request` against the registry's token endpoint) and log in as `BEARER_TOKEN` **(verify in the console** before relying on it; the `read repos` statement in the `iam` module is there for this).

## 7. Database: roles and pgvector

On app VM 1, once:

1. Copy the kit to every VM. Only committed files, never env or secret files: `deploy/production/README.md`, step 5.1. (`scripts/deploy.sh --sync-kit` does this as part of a deploy.)
2. Run `deploy/production/db/oci-init.sql` as the DB system's admin user. The exact command is at the top of the file. `PGPASSWORD` is the `db-admin-password` secret; the other three are the role passwords from your env files.

It creates the roles `bina`, `bina_app`, `bina_queue`, `bina_licence_scan`, `bina_submission` and `keycloak`, the databases `bina` and `keycloak`, and the `vector` extension. **(verify in the console:**
- that the admin user has `CREATEROLE` and `CREATEDB` (`\du` in psql), because the script depends on it;
- that pgvector is offered for PostgreSQL 16 in the region, and whether it must first be allowed in a custom configuration. If so, create that configuration, set `db_config_id`, apply, and run the script again.)

## 8. First deploy

On each VM, write its env files from the vault (instance principal, mode 0600, nothing printed):

```sh
V=<vault_id> P=<secret_prefix> K=/opt/manara/kit/deploy/production/scripts
sudo env MANARA_OCI_VAULT_ID="$V" MANARA_OCI_SECRET_PREFIX="$P" sh $K/oci-fetch-env.sh app       # app VMs (also node.env)
sudo env MANARA_OCI_VAULT_ID="$V" MANARA_OCI_SECRET_PREFIX="$P" sh $K/oci-fetch-env.sh worker    # worker VM
sudo env MANARA_OCI_VAULT_ID="$V" MANARA_OCI_SECRET_PREFIX="$P" sh $K/oci-fetch-env.sh migrate   # app VM 1, migrate/cli only
sudo sh /opt/manara/kit/deploy/production/scripts/node.sh app check-env          # or: node.sh worker check-env
```

Then follow `deploy/production/README.md`, steps 7 and 8, with this `deploy.conf` on the operator machine:

```sh
MANARA_REGISTRY=<ocir_registry>
MANARA_ORG=<ocir_org>
MANARA_APP_HOSTS="<app VM 1 IP> <app VM 2 IP>"
MANARA_WORKER_HOSTS="<worker VM IP>"
MANARA_PUBLIC_URL=https://app.<customer-domain>.sa
```

1. App VM 1 alone, in this order (as in `deploy/production/keycloak/README.md`):
   1. `migrate.sh <registry> <org> <sha>`, then `node.sh app up <registry> <org> <sha>`. Keycloak imports the realm.
   2. Replace the bootstrap admin: create a named master-realm admin, give it the `admin` role, set its password, delete the bootstrap user. Store the password in the `keycloak-admin-password` secret. Enrol its OTP after section 9, once the licence install is done.
   3. `sudo env KC_ADMIN_USER=<named admin> sh .../scripts/keycloak-harden.sh` (it prompts for the password).
2. The rest: `set -a; . ./deploy.conf; set +a; scripts/deploy.sh --skip-migrate <sha>`. App VM 2 joins the Keycloak cluster; the worker starts; the smoke test runs.

## 9. The customer's tenant and licence

The on-premise install has one tenant, created with the licensing command instead of `app.platform company create` (`docs/operations/licensing.md`, "On-premise first run").

1. **The first admin user.** In the `manara` realm, create the customer's admin user with a verified email: with `kcadm.sh` inside the Keycloak container, or the admin console over a tunnel (`deploy/production/keycloak/README.md`).
2. **Install.** `install` signs in to the master realm with the password grant of `admin-cli`, which fails for an admin with OTP. Use a **temporary** master-realm admin without OTP, created for this run and deleted right after:
   1. With `kcadm.sh` inside the Keycloak container (signed in as the named admin): create user `p3dai-install-tmp` in realm `master`, give it the `admin` role, set a fresh password (prompted).
   2. Add `KEYCLOAK_ADMIN=p3dai-install-tmp` and `KEYCLOAK_ADMIN_PASSWORD=<that password>` to `/etc/manara/migrate.env` for this run only, then:

   ```sh
   sudo sh /opt/manara/kit/deploy/production/scripts/cli.sh app.licensing install \
     --name "<Customer legal name>" --country SA --admin-email <admin@customer.sa>
   ```

   It refuses unless `BINA_EDITION=on_premise`. It prints `Tenant id: <uuid>`. It is safe to run again. It reaches Keycloak through `BINA_OIDC_INTERNAL_URL` (`http://keycloak:8080/auth` in `migrate.env`), not the public address, where Caddy blocks the admin API.
   3. Delete `p3dai-install-tmp` from the master realm, and remove the two lines from `migrate.env`.
   4. Now enrol OTP on the named master-realm admin.
3. **Licence.** On the offline licence machine, issue the licence for that tenant id and the `on_premise` edition (`backend/tools/licence/README.md`). Upload it as the customer's admin in the web app (Settings, Licence), or from app VM 1:

   ```sh
   sudo sh /opt/manara/kit/deploy/production/scripts/cli.sh app.licensing upload --tenant <tenant-uuid> /work/<customer>.bina-licence
   ```

4. **Clean up.** `sudo rm -f /etc/manara/migrate.env`.
5. **MFA for admins:** `scripts/keycloak-harden.sh --otp-for-admins`.
6. **AI.** Apply the customer's AI decision: add the model key or the in-Kingdom gateway in the AI settings, with a monthly spend cap.

## 10. Smoke test and go-live

1. `scripts/smoke.sh https://app.<customer-domain>.sa` must pass (it also runs at the end of `deploy.sh`).
2. The manual walk-through in `laptop/SMOKE.md` with the customer's admin: sign in, portfolio, a document question, tender levelling, one Agent turn.
3. After a week of WAF logs without false positives, set `waf_block = true` and apply.
4. Set up alerts in OCI Monitoring and Notifications: load balancer unhealthy backends, 5xx rate, DB CPU, storage and connections, certificate expiry. Optionally the Oracle Cloud Agent's custom-logs plugin to ship `/var/lib/docker/containers/*/*-json.log` to OCI Logging **(verify in the console** that the plugin is available for Ubuntu images).

## 11. Upgrades and rollback

1. Copy the new release into the customer's OCIR (step 6).
2. Tell the customer's approver; agree a window.
3. Take a manual DB backup first (console: the DB system > Backups > Create backup).
4. `scripts/deploy.sh <sha>`: pull everywhere, migrate once, app VMs one at a time, then the worker, then the smoke test; automatic rollback on failure. If `deploy/production` changed, add `--sync-kit`.
5. Rollback: `scripts/rollback.sh` (the previous tag) or `scripts/rollback.sh <sha>`. It does not undo migrations; for a migration that damaged data, restore the database (below), then roll back the code.

Optional drain hooks (`MANARA_DRAIN_CMD`, `MANARA_UNDRAIN_CMD`) can mark the backend drained with `oci lb backend update --drain true` and back **(verify in the console** the exact CLI arguments). Without them, the health check removes a restarting VM after about 30 seconds.

## 12. Backups and restore

- **Database:** automatic daily backups at 23:00 UTC (02:00 Riyadh), kept `db_backup_retention_days` (14) days, plus manual backups before upgrades. **(verify in the console** whether point-in-time recovery is offered and for how long.)
- **Files:** the bucket keeps old versions for 90 days. A copy to another region would take data out of the region; do it only if the customer asks and has a second Saudi region (Jeddah and Riyadh).
- **Secrets:** the vault keeps every secret version. `BINA_SECRETS_KEY` is also kept offline by the customer. The licence private key never leaves our offline machine.
- **Restore drill, before go-live and then every quarter:**
  1. Restore the latest backup to a **new** DB system (console: Backups > Restore).
  2. Point a copy of the env files at it (on a test VM, or on the install during a window).
  3. Deploy the current SHA, run the smoke test.
  4. Write down the time taken and the data-loss window. Delete the test DB system.

## 13. Handover

Give the customer, in writing:
- the Terraform folder for their install (it holds no secrets or keys) and where its state lives;
- the list of resources (Terraform outputs), the vault and secret names, who may read them;
- this runbook and `deploy/production/README.md`;
- the support process: who to call, response times, how upgrades are scheduled.

Then reduce our access to what support needs:
- remove our API keys and Customer Secret Keys from the installer user (or disable the user until the next upgrade);
- narrow `bastion_client_cidrs` to the support ranges, and apply;
- delete any local copies of env files and tokens on our machines.

## Verify in the console (open items)

Confirm each of these in the customer's tenancy before go-live, and note the answer here for the next install:

1. pgvector: offered for OCI Database with PostgreSQL 16 in the region; whether `vector` is marked trusted there (`oci-init.sql` creates it as `bina`, the owner of database `bina`, which stock PostgreSQL 16 allows only for trusted extensions; otherwise it falls back to the admin user); whether it must be allowed in a custom configuration first (`db_config_id`).
2. The DB admin user's privileges (`CREATEROLE`, `CREATEDB`, not superuser), and any reserved user names (`manara_admin` is used).
3. The DB shape name (`PostgreSQL.VM.Standard.E5.Flex`; older provider examples use names like `PostgreSQL.VM.Standard.E4.Flex.2.32GB`), the node count for HA (`instance_count = 2`), point-in-time recovery, and the `maintenance_window_start` format (`SUN 23:00` is used).
4. The DB admin password from Vault: `password_type = VAULT_SECRET`, the secret version number (2), the policy that lets the PostgreSQL service read it, and the password rule (length, character classes, allowed special characters).
5. The VM shape `VM.Standard.E5.Flex` and the Ubuntu 22.04 image lookup (`Canonical Ubuntu`, `22.04`) in the region.
6. The number of availability domains in `me-riyadh-1` and `me-jeddah-1` (the kit spreads over fault domains when there is one).
7. OCIR host form (`<region>.ocir.io` or a region-key host) and the user-name form for docker login; the instance-principal bearer-token alternative.
8. The policy resource-family names (`postgres-db-family`, `waf-family`, `bastion-family`, `certificate-family`) and the `target.vault.id` condition on `secret-bundles`; group and dynamic-group names in identity-domain tenancies.
9. The load balancer cipher-suite name (`oci-default-http2-tls-12-13-ssl-cipher-suite-v1`) and whether an HTTP/2 suite is accepted on a listener with protocol `HTTP` (else pick a non-HTTP/2 TLS 1.2/1.3 suite), the reserved public IP on the flexible load balancer, the use of an OCI Certificates certificate on the listener, and the `X-Forwarded-For` / `X-Forwarded-Proto` headers it adds.
10. The WAF protection capability keys (`9300000`, `9410000`) and the action types.
11. The Object Storage S3 compatibility endpoint for the namespace, path-style addressing, and the Customer Secret Key with the bucket-scoped policy.
12. The bastion's dynamic port forwarding (SOCKS5) sessions in the region (the bastion has `dns_proxy_status = ENABLED` for them).
13. The host firewall rules on OCI's Ubuntu images and the ports cloud-init opens.
14. The Oracle Cloud Agent's plugins on Ubuntu (Bastion, custom logs).
15. The Object Storage service statement `Allow service objectstorage-<region> to manage object-family ... where target.bucket.name = ...` that the lifecycle policy needs.
16. The dynamic group created by the customer's administrator: the compartment rule and the policy that names it.
