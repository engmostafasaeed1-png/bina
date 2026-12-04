# Project 3D AI production run kit (Huawei Cloud Riyadh)

This kit implements phase 1 of `docs/operations/production-deployment-plan.md` (sections 3 and 4). The same images run on every VM, under Docker Compose, behind the ELB and WAF. The infrastructure itself (VPC, security groups, ELB, WAF, VMs, RDS, OBS, SWR, CSMS) is in `deploy/terraform/`.

```
Internet ─► WAF ─► ELB  (TLS ends here: HTTPS 443 with the domain's certificate; HTTP 80 redirects)
                    │  plain HTTP inside the VPC, to port 80 of each app VM
                    ├─► app VM 1 ┐  Caddy :80→8080 · frontend · api · Keycloak (clustered with VM 2)
                    └─► app VM 2 ┘
                        worker VM   worker  ──► Keycloak :8180 on the app VMs (user directory)
                        RDS PostgreSQL 16 + pgvector (databases bina, keycloak) · OBS bucket · SWR · CSMS
```

## What is here

| File | Purpose |
|---|---|
| `docker-compose.app.yml` | App VM services: Caddy, frontend, api and Keycloak. Every container has a healthcheck, runs non-root (except Keycloak's own uid 1000 image user), has a read-only root filesystem (except Keycloak), dropped capabilities, a memory limit and log rotation. |
| `docker-compose.worker.yml` | Worker VM service: the job worker. |
| `Caddyfile` | Caddy behind the ELB, plain HTTP. It has the same routes and `/auth` allow-list as `laptop/Caddyfile.tmpl`, plus HSTS and the other security headers, and serves `/config.json` from `MANARA_ORIGIN`. |
| `uvicorn-log.json` | The `--log-config` file for uvicorn. Every api line is JSON from the first one, including startup lines and tracebacks (as `exc_type` only). |
| `env/*.env.example` | Names and placeholders for `/etc/manara/app.env`, `worker.env` and `migrate.env`. The real values live in CSMS. |
| `db/rds-init.sql` | One-time RDS setup: the roles, the `bina` and `keycloak` databases, and pgvector. It runs as `root`. |
| `db/oci-init.sql` | The same setup for OCI Database with PostgreSQL (customer installs). It runs as the DB system's admin user and enables pgvector with `CREATE EXTENSION`. |
| `keycloak/` | The production policies script and the Keycloak notes (`keycloak/README.md`). |
| `scripts/deploy.sh` | Deploys a release: pull, migrate once, roll the app VMs one at a time, then the workers, smoke test, and automatic rollback. |
| `scripts/rollback.sh` | Puts the previous tag (or a given one) back on every VM. |
| `scripts/node.sh` | What runs on one VM; `deploy.sh` calls it over ssh. |
| `scripts/migrate.sh`, `scripts/cli.sh` | One-off containers. These are the only places that use the owner database URL and the provisioning secret. |
| `scripts/smoke.sh` | Post-deploy checks through the public URL. |
| `scripts/backup-check.sh` | Optional. Checks the RDS backup policy and that the last backup is recent, with `hcloud`. |
| `scripts/keycloak-harden.sh` | Applies the Keycloak password, brute-force and MFA policies. |
| `scripts/oci-fetch-env.sh` | OCI only: writes `app.env`, `worker.env`, `migrate.env` (and `node.env`) from the install's OCI Vault with the VM's instance principal, mode 0600, and can log Docker in to OCIR. |

**Customer installs on Oracle Cloud.** The same kit runs a dedicated install (`BINA_EDITION=on_premise`) in a customer's OCI tenancy, with the infrastructure from `deploy/terraform-oci/`. The differences are in the env values (commented OCI alternatives in `env/*.env.example`), `db/oci-init.sql` and `scripts/oci-fetch-env.sh`. Runbook: `docs/operations/oci-customer-install.md`.

The scripts are POSIX `sh`; `keycloak/harden-realm.sh` is bash and runs inside the Keycloak container. Run them on Linux (the VMs or a Linux bastion).

## Decisions

- **The ELB terminates TLS. There is no passthrough.**
  - The certificate lives in the ELB (Huawei SCM or an uploaded certificate). The WAF inspects decrypted traffic. Caddy needs no certificate, no ACME and no state.
  - Traffic from the ELB to the VMs is plain HTTP inside the VPC.
  - The app VMs' security group admits port 80 from the ELB's subnet only.
  - The ELB's HTTP listener redirects to HTTPS. Caddy sends HSTS (one year, with subdomains, no preload yet).
- **Proxy trust.** The ELB sets `X-Forwarded-For` and `X-Forwarded-Proto`. The trust chain:

  | Who | Trusts headers from | Setting |
  |---|---|---|
  | Caddy | `MANARA_ELB_SUBNETS` only | `trusted_proxies`, strict |
  | Keycloak | Caddy's fixed container address only | `--proxy-trusted-addresses` |
  | uvicorn and the bid-submission rate limit | Caddy's address plus the ELB ranges (one list, `MANARA_PROXY_CIDRS`) | `BINA_FORWARDED_ALLOW_IPS` and `BINA_TRUSTED_PROXIES` |

  As a result the api sees the real caller's address, never the ELB's.

  The source range to trust depends on the ELB type:
  - **Dedicated ELB:** its backend subnet.
  - **Shared ELB:** `100.125.0.0/16`.

  Confirm the range in the console.
- **Timeouts.**
  - **ELB HTTPS listener:** idle timeout 600 s; request and response timeouts 300 s, which is the ELB maximum (`deploy/terraform/modules/edge`). A response must therefore start within 300 s. Cited answers over long contracts take minutes, so they stream server-sent events, which Caddy flushes at once; keep every non-streaming endpoint under 300 s to its first byte.
  - **ELB TLS policy:** `tls-1-2` (TLS 1.2 and later). The provider's default, `tls-1-0`, is not acceptable.
  - **Health check:** HTTP `GET /api/health/ready` on port 80, interval 10 s, **timeout at least 4 s** (the readiness worst case is about 3 s), 3 failures to mark a VM down.
  - **Sticky sessions:** none needed. The api is stateless and Keycloak is clustered.
- **Images.** `release.yml` pushes `${REGISTRY}/${ORG}/manara-backend:<git sha>` and `manara-frontend:<git sha>` (plus `:main`). Always deploy a SHA, never `main`. Keycloak and Caddy use pinned upstream images.

## Secrets

Every secret is generated fresh for each environment. None is reused from the laptop or staging.

**Where the values live.** Each env file is one CSMS secret, whose text is the whole file:

| CSMS secret | File | Where it goes |
|---|---|---|
| `manara-<env>-app-env` | `/etc/manara/app.env` | each app VM |
| `manara-<env>-worker-env` | `/etc/manara/worker.env` | each worker VM |
| `manara-<env>-migrate-env` | `/etc/manara/migrate.env` | app VM 1, only while running `migrate.sh` or `cli.sh`; remove it afterwards |

**Writing a file on a VM.** Use KooCLI as root, through an IAM agency or a read-only user scoped to that one secret:

```sh
umask 077
hcloud CSMS ShowSecretVersion --cli-region=<region-id> --secret_name=manara-prod-app-env --version_id=latest \
  | jq -r .version.secret_string > /etc/manara/app.env
```

**Placeholders.** `node.sh` refuses to start while any `<placeholder>` is left in an env file. It warns when a file's mode is not 600.

**Generating values.** Generate them on a trusted machine:
- Passwords and client secrets: `openssl rand -base64 32 | tr -d '/+='`.
- `BINA_SECRETS_KEY`: `python3 -c "import base64,os;print(base64.urlsafe_b64encode(os.urandom(32)).decode())"`. Store it in CSMS and back it up offline. **Losing it loses every stored AI key.**

**Per-VM files.** These are not secret:
- `/etc/manara/node.env` (app VMs only): `MANARA_NODE_IP=<this VM's private address>`.
- `/etc/manara/release.env`: written by `node.sh`. Never edit it by hand.

## First-time setup (once per environment, staging first)

1. **Owner decisions and infrastructure.** Apply `deploy/terraform/` for this environment. Then confirm the following in the console:
   - RDS PostgreSQL 16, on the latest minor version, primary plus standby, backups kept for 7–14 days;
   - the OBS bucket: private, versioning on;
   - the SWR organisation;
   - the ELB listeners and the WAF policy;
   - the security groups:

     | Port | Allowed from |
     |---|---|
     | 80 | ELB subnet |
     | 7800 and 57800 | between the app VMs |
     | 8180 | worker VMs |
     | 22 | bastion only |
2. **Production licence key pair.** Without it, a release build refuses to start. Do this once, on an offline machine, by the owner only:
   1. `cd backend && uv run python -m tools.licence keygen` (see `backend/tools/licence/README.md`).
   2. Keep the private key offline, in two safe places. It never goes into the repo, CI, a server or CSMS.
   3. Paste the public key into `RELEASE_KEYS` (`backend/app/licensing/keys.py`), commit and merge. CI then builds the first deployable release image.

   Full checklist: `docs/operations/licensing.md`.
3. **CI secrets.** In the repository settings, add `SWR_REGISTRY`, `SWR_ORG`, `SWR_USERNAME` and `SWR_PASSWORD` (SWR's long-term login). The next merge to `main` pushes images tagged with the commit SHA.
4. **VM preparation**, on each VM:
   1. Install Docker Engine with the compose plugin (v2.24 or later), `curl` and `jq`.
   2. Run `docker login` to SWR with a pull-only credential.
   3. Create the `manara` ssh user with passwordless sudo, and `/etc/manara` (mode 700).
   4. Install the cloud log agent (LTS ICAgent), collecting `/var/lib/docker/containers/*/*-json.log`, kept for 90 days.
5. **Kit and env files.**
   1. From the operator machine: `scripts/deploy.sh --sync-kit` copies the committed kit (git `HEAD` only: never env, conf, key or secret files) and replaces `/opt/manara/kit` whole, root-owned and not writable by others. If you copy it by hand, copy only committed files and keep secrets out of the kit: they belong in `/etc/manara`.
   2. Write `app.env` and `node.env` on the app VMs, and `worker.env` on the worker VMs, from CSMS (see Secrets).
   3. Check each VM: `sudo sh /opt/manara/kit/deploy/production/scripts/node.sh app check-env` (on worker VMs: `node.sh worker check-env`).
6. **Database roles and pgvector.** Run `db/rds-init.sql` once as RDS `root`, from app VM 1. The command is at the top of the file. Part 3 enables pgvector through `control_extension`, which only `root` may call. Migration 0001 then finds the extension in place.
7. **Keycloak, the first node alone.** On app VM 1:
   1. Write `migrate.env`, then run `sudo sh .../scripts/migrate.sh <registry> <org> <sha>`.
   2. Run `sudo sh .../scripts/node.sh app up <registry> <org> <sha>`. Keycloak imports the realm.
   3. Run `sudo sh .../scripts/keycloak-harden.sh`.
   4. Replace the bootstrap admin (`keycloak/README.md`).
8. **The rest.** From the operator machine: `scripts/deploy.sh --skip-migrate <sha>`. It brings up app VM 2 (which joins the Keycloak cluster; check its log for a cluster view with 2 members) and the workers, then runs the smoke test.
9. **The platform owner's account.** On app VM 1:

   ```sh
   printf '%s\n' "$OWNER_PW" | sudo sh .../scripts/cli.sh app.platform owner create --email owner@example.sa --password-stdin
   ```

   Then run `keycloak-harden.sh --otp-for-admins`.
10. **AI go-live.** Sign in as the owner and add the Claude key in the AI console. Set the routing and the monthly spend cap (plan, section 4.9).
11. **Restore drill.** Run it on staging before go-live (see Backups and restore).

## Every release

1. Merge to `main`. CI builds, scans and pushes both images, tagged with the commit SHA. Check the run summary.
2. Deploy to **staging**:

   ```sh
   set -a; . ./staging.conf; set +a
   scripts/deploy.sh <sha>
   ```

   The conf file sets `MANARA_REGISTRY`, `MANARA_ORG`, `MANARA_APP_HOSTS`, `MANARA_WORKER_HOSTS` and `MANARA_PUBLIC_URL`. A single-VM staging runs `sudo sh scripts/deploy.sh --local <sha>` on the VM itself.
3. Do the manual smoke test on staging (`laptop/SMOKE.md`): sign in, portfolio, a document question, tender levelling, one Agent turn.
4. Deploy the same SHA to **production** with `production.conf`. What `deploy.sh` does:
   1. Pulls the images on every VM. If a pull fails, nothing has changed.
   2. Runs `migrate.sh` once, on app VM 1.
   3. Restarts each app VM in turn and waits until it answers `/api/health/ready` through Caddy.
   4. Updates the workers.
   5. Runs `smoke.sh` against `MANARA_PUBLIC_URL`.

   If any step after the migration fails, every VM already moved goes back to the previous tag.

   **Optional drain hooks.** To avoid errors while a VM restarts, set `MANARA_DRAIN_CMD` and `MANARA_UNDRAIN_CMD`. They receive the VM's address. Point them at commands that set the VM's ELB backend weight to 0 and back with `hcloud ELB`. Without them, the ELB health check takes the VM out after about 30 s; in-flight requests on that VM can fail.
5. **Where the deployed tag is recorded:**
   - on each VM: `/etc/manara/release.env` (current) and `/etc/manara/release-history`;
   - on the operator machine: `~/.manara-deploys.log`.

**Migrations must stay backward compatible with the previous release.** Add columns and tables in one release, and remove the old ones a release later. A rollback moves the code back, never the schema.

## Rollback

- `scripts/rollback.sh` goes back to the tag before the current one, as recorded on app VM 1. `scripts/rollback.sh <sha>` goes to a given tag.
- Both run `deploy.sh --skip-migrate`.
- A migration that damaged data is not undone by a rollback. Restore the database to a point in time before the release (see below), then roll back the code.

## Onboarding a company

Run these on app VM 1, with `migrate.env` in place. Remove it afterwards.

1. **Create the company.** The command creates the company and its first admin, and prints the tenant id:

   ```sh
   printf '%s\n' "$ADMIN_PW" | sudo sh .../scripts/cli.sh app.platform company create \
     --name "Acme Developments" --admin-email admin@acme.example --country SA --seats 10 --password-stdin
   ```

   Give an initial password of at least 12 characters (the realm's policy).
2. **Issue the licence**, on the offline machine that holds the private key: `python -m tools.licence issue ...` for that tenant id (`backend/tools/licence/README.md`).
3. **Upload the licence.** Copy the file to app VM 1, then, from its directory:

   ```sh
   sudo sh .../scripts/cli.sh app.licensing upload --tenant <tenant-uuid> /work/acme.bina-licence
   ```

   The upload is audited as `operator:cli`. Refusal codes are listed in `docs/operations/licensing.md`.
4. **Add users** as needed, with `cli.sh app.platform company user add --company "Acme Developments" --email ... --role ... --seat --password-stdin`. The company admin can also invite users in the app.
5. **Require MFA for admins.** Run `scripts/keycloak-harden.sh --otp-for-admins`. The new admin enrols an authenticator app at the next sign-in.
6. **File formats.** Confirm the customer's P6, ERP and Aconex file formats.

## Health, logs and alerts

- **Health endpoints.**
  - `GET /api/health`: liveness.
  - `GET /api/health/ready`: database, object storage and Keycloak, each with its own timeout. 200 means `ready`, 503 means `not_ready`, with per-check codes. The ELB and the api's container healthcheck use it.
- **Logs.**
  - api and worker: one JSON object per line (`ts`, `level`, `logger`, `msg`, `request_id`, `tenant_id`). Exceptions appear as `exc_type` only.
  - Keycloak: JSON console output.
  - Caddy: JSON runtime logs. Caddy keeps no access log, because request paths can hold bid-submission tokens. The api's access log masks those tokens. If you turn on the ELB's access log, keep it short-lived.
- **Alerts** to set up in Cloud Eye and LTS (plan, section 4.6):

  | Alert | Condition |
  |---|---|
  | Site down | ELB: unhealthy backends, or an external HTTPS probe of `/api/health/ready` |
  | Error rate | ELB 5xx, or LTS `level=ERROR` |
  | Worker stuck | The worker container is unhealthy: no round for 15 minutes. Watch the `health_status` events in the Docker log, or a cron job running `docker inspect` that pushes a custom metric. |
  | Database | RDS CPU, storage and connection count |
  | Backups | `scripts/backup-check.sh` from cron, alerting on a non-zero exit |
  | Certificate | Expiry of the ELB certificate |
  | AI spend | 80% of the monthly cap (AI console) |

## Backups and restore

- **RDS:** automated daily backups, point-in-time recovery for 7–14 days, a standby in a second availability zone. `scripts/backup-check.sh` verifies the policy and the age of the newest backup.
- **OBS:** versioning on, plus a daily cross-bucket replication or copy.
- **Restore drill.** Run it on staging before go-live, then every quarter:
  1. Restore RDS to a point in time, as a new instance.
  2. Point staging's env files at it.
  3. Deploy, then run the smoke test.
  4. Write down the recovery time and the data-loss window achieved.
- **Secrets.** `BINA_SECRETS_KEY` and the licence private key are not in any database backup. Back them up separately, as described above.
