# Project 3D AI — Production Deployment Plan

Date: 2026-12-01 · Status: draft for the owner's decisions (section 2) · Target: first paying customers in Saudi Arabia

## 1. Where we start from

The product is built and tested: about 2,750 backend and 1,400 frontend tests run green in CI, including the release-image checks. What exists today for running it:

| Area | Today | Gap for production |
|---|---|---|
| Images | `backend/Dockerfile` (release build by default, dev key stripped and checked in CI); `frontend/Dockerfile` (Next standalone) | Images are **not pushed anywhere**. CI does not build the frontend image. The backend image's default command (`app.main:app`) is wrong: the laptop overrides it with `app.main:create_app --factory`. |
| Run kit | `laptop/docker-compose.laptop.yml`: db, s3 (SeaweedFS), Keycloak (prod mode), mail (Mailpit), api, worker, frontend, Caddy; healthchecks, log rotation, memory limits | Single machine, local TLS, local mail, no high availability. No Helm, Terraform or Kubernetes files exist. |
| Licensing | Vendor tool `backend/tools/licence`; release build refuses to start until a production public key is in `RELEASE_KEYS` | **No production key pair exists yet**, so a release build cannot start. |
| Database | 36 Alembic migrations; RLS; roles `bina` (owner), `bina_app` (runtime), `bina_submission` (NOLOGIN, public bid link) | Migrations run from CI or the laptop CLI only; no deploy-time migration job. Managed PostgreSQL has no superuser, so the role scripts must be adapted. |
| Sign-in | Keycloak 26 realm `realm-manara.json` (no test users); Caddy blocks the admin console and other realms | A production realm, admin access path, password and MFA policy, real SMTP. |
| Email | `app/mail.py` over SMTP; Mailpit on the laptop | A real SMTP provider and sender domain (SPF, DKIM, DMARC). |
| Observability | `GET /health` (no dependency checks); worker heartbeat file; audit log; AI usage records | No metrics, central logs, error tracking or alerts. |
| Backups | Laptop only: encrypted manual backup and restore (`manara.ps1 backup/restore`) | Automated backups, point-in-time recovery and a tested restore. |

The master design (`docs/specs/2026-11-22-ai-construction-platform-design.md`) already chose: **Edition 1, multi-tenant SaaS hosted in Riyadh**; cloud-neutral code; Huawei Cloud ME-Riyadh as the reference cloud (Kubernetes CCE, RDS for PostgreSQL, OBS via the S3 API); Helm and Terraform.

## 2. Decisions the owner must make

1. **Cloud provider in Saudi Arabia: DECIDED 2026-12-01, Huawei Cloud Riyadh.** Checks:
   - The region has been live since September 2023, in an STC/Center3 data centre, with three availability zones.
   - Huawei's RDS for PostgreSQL documentation lists **pgvector** on the latest minor versions of PostgreSQL 12 and later. It is enabled with `SELECT control_extension('create','vector');`, not `CREATE EXTENSION`, so migration 0001 needs a managed-DB path.
   - Still to confirm in the console: RDS PostgreSQL 16, CCE, OBS, SWR, ELB and WAF available in the Riyadh region.

   The other options that were considered: The master spec names Huawei Cloud (Riyadh). Alternatives with Saudi regions include Oracle Cloud (Jeddah, Riyadh), Google Cloud (Dammam) and local providers such as STC Cloud. *Recommendation:* keep Huawei Cloud Riyadh, as specified. Before committing, confirm that its managed PostgreSQL offers PostgreSQL 16 with the **pgvector** extension (the product uses it); if not, run PostgreSQL on a VM or pick another provider.
2. **Where the AI runs (data residency).** Claude through Anthropic's API processes data outside Saudi Arabia, which is a cross-border transfer under PDPL. The options:
   - (a) customer consent plus a data processing agreement for AI processing abroad;
   - (b) a provider offering Claude in or near the region, if one is available when we launch;
   - (c) an in-Kingdom model for sensitive customers through the any-LLM gateway (OpenAI-compatible).

   *Recommendation:* (a) at launch, with (c) offered as an option. The platform already supports any model per company.
3. **Domain and brand:** for example `app.<yourdomain>.sa`, plus the email sender domain.
4. **Email provider** for invitations and notices: Huawei SMN or SMTP, SendGrid, Amazon SES, or the customer's own mail server.
5. **Launch size:** the number of customers and users in the first 6 months. This sets the machine sizes and cost.

## 3. Target architecture (launch)

Start simple and highly available. Move to Kubernetes when there are more than about 10 active companies.

```
Internet ──► WAF + Load balancer (TLS, your domain)
              │
              ├─► 2 × app VMs (Docker Compose, same images on both)
              │      Caddy · frontend · api · Keycloak
              │
              ├─► 1 × worker VM (worker container; scale to 2 when needed)
              │
              ├─► Managed PostgreSQL 16 + pgvector (primary + standby, PITR)
              │      databases: bina (app) and keycloak
              ├─► Object storage (S3 API, versioning on, private)
              ├─► Container registry (private)
              └─► Secrets manager / KMS
```

- **Phase 1 (launch):** VMs running the same Docker Compose services as the laptop kit, behind a managed load balancer. It is the fastest route, because the kit already runs, has healthchecks, and is tested.
- **Phase 2 (growth):** Helm charts on managed Kubernetes (CCE), as in the master spec, when scaling, zero-downtime upgrades or a dedicated single-tenant edition need it.
- **Environments:** `staging` (one small VM plus a small DB, the same images) and `production`. Every release goes to staging first.

### 3.1 Customer installs on Oracle Cloud (added 2026-12-04)

The first customer runs Project 3D AI in **their own OCI tenancy** as a dedicated install (`BINA_EDITION=on_premise`), not on our Huawei SaaS. It uses the same architecture and the same run kit (`deploy/production`), with OCI Terraform in `deploy/terraform-oci/`: a flexible load balancer with WAF, OCI Database with PostgreSQL 16, Object Storage through its S3 API, OCIR, OCI Vault and OCI Bastion. Design: `docs/specs/2026-12-04-oci-on-premise-design.md`. Step-by-step install, upgrades, backups and handover: [`oci-customer-install.md`](oci-customer-install.md).

## 4. Work to do

### 4.1 Release build and images (about 3 days)

- Generate the **production licence key pair** offline with `backend/tools/licence keygen`. Keep the private key off the servers and backed up in two safe places. Paste the public key into `RELEASE_KEYS`.
- Fix the backend image's default command to `app.main:create_app --factory`.
- Add a frontend image build to CI.
- Push the release images to a private registry, tagged by git commit, on every merge to `main`.
- Add an image vulnerability scan (for example Trivy) to the release job.

### 4.2 Infrastructure as code (about 4 days)

- Terraform for the network (VPC, subnets, security groups), load balancer and WAF, VMs, managed PostgreSQL, object storage bucket, registry, DNS and certificates, and the secrets store.
- Two workspaces: `staging` and `production`.

### 4.3 Production run kit (about 4 days)

Built in `deploy/production/` (see its README.md runbook); the role setup for RDS is `deploy/production/db/rds-init.sql`.

- `deploy/production/docker-compose.yml`, derived from the laptop kit:
  - no db, s3 or mail containers (managed services instead);
  - Caddy behind the load balancer, with `BINA_TRUSTED_PROXIES` set to the load balancer's range;
  - Keycloak against the managed `keycloak` database.
- **Migration job:** a one-off `cli` container holding the owner database URL runs `alembic upgrade head` before api and worker start on every release. No other container gets the owner URL.
- Managed PostgreSQL role setup: create `bina` (owner, with CREATE ROLE but not superuser), `bina_app` (NOSUPERUSER NOBYPASSRLS) and `bina_submission`. Confirm `check_runtime_role` passes at API startup.
- A deploy script: pull images, run migrations, roll the app VMs one at a time, run the smoke test, roll back to the previous tag on failure.

### 4.4 Sign-in and email (about 2 days)

- Production Keycloak realm from `realm-manara.json`:
  - password policy and MFA for admins;
  - brute-force protection;
  - the admin console reachable only through a VPN or IP allow-list (Caddy already blocks it publicly).
- SMTP settings (`BINA_SMTP_*`), with SPF, DKIM and DMARC on the sender domain.

### 4.5 Secrets (about 1 day)

- Generate fresh, strong values for every secret:
  - `BINA_SECRETS_KEY` (Fernet), `BINA_SUBMISSION_RATE_KEY`, database passwords and Keycloak client secrets;
  - S3 keys and the Anthropic key, which is entered in the AI console and encrypted.
- Store them in the cloud secrets manager. Never commit them, never put them in images, and never reuse laptop values.
- Set `BINA_EDITION=saas`, `BINA_AI_BACKEND=settings`, and `BINA_PUBLIC_APP_URL` to the real domain.
- Set the run settings (not secrets) for the api and worker:
  - `BINA_LOG_FORMAT=json` (one JSON object per line, with `request_id` and `tenant_id`);
  - `BINA_WEB_WORKERS` (api processes per container, default 2);
  - `BINA_FORWARDED_ALLOW_IPS` to Caddy's address, so uvicorn trusts only its forwarded headers;
  - `BINA_TRUSTED_PROXIES` to the Caddy and load balancer ranges (submission rate limits).

### 4.6 Observability (about 3 days)

- `GET /health/ready` with real checks (database, object storage, Keycloak) for the load balancer; keep `/health` as liveness.
- JSON logs with a request id, shipped to the cloud log service and kept for 90 days.
- Error tracking (for example a self-hosted Sentry or the cloud's equivalent).
- **Alerts:**
  - the site is down;
  - error rate;
  - the worker heartbeat is stale;
  - database CPU or storage;
  - certificate expiry;
  - **AI spend reaching 80% of the monthly cap**.

### 4.7 Backups and recovery (about 2 days)

- Managed PostgreSQL: automated daily backups, point-in-time recovery for 7–14 days, and a standby in another availability zone.
- Object storage: versioning plus a daily copy to a second bucket; check whether a second Saudi region exists.
- **A restore drill on staging before go-live, then every quarter.** Write down the recovery time and the data-loss window actually achieved.

### 4.8 Security (about 1 week, partly external)

- WAF rules, TLS 1.2+, security headers (Caddy sets some already) and rate limits.
- An **external penetration test** of the production-like staging site; fix its findings before launch.
- PDPL: a privacy notice, a data processing agreement template, a record of processing, the AI cross-border decision (section 2.2), and a retention and deletion policy (the company wipe CLI already exists).

### 4.9 AI go-live (about 2 days)

- Add the Claude key in the AI console.
- Route:
  - `analysis`, `agent` and `agent_review` to Claude Opus 5.5;
  - `agent_fast` to a cheaper model;
  - other jobs as today.
- Run the live accuracy evaluations (`evals-live.yml`, paid, needs the owner's OK) and the tools check.
- Set the monthly spend cap.
- One live test of web search and the Tender Agent, which have only been tested with mocks so far.

### 4.10 Launch runbook (about 2 days)

- Smoke test after every deploy, based on `laptop/SMOKE.md`: sign in, portfolio, document question, tender levelling, Agent turn.
- First customer onboarding:
  - `python -m app.platform company create`;
  - issue and upload their licence (`python -m app.licensing upload`);
  - invite users;
  - confirm their P6, ERP and Aconex file formats.
- On-call contact, a support email and an incident checklist.

## 5. Timeline

Estimated at about **5–6 weeks** for one engineer with Claude, plus the external penetration test.

| Week | Work |
|---|---|
| 1 | Owner decisions; licence key pair; image fixes; registry and CI push |
| 2 | Terraform for staging; production run kit; migration job |
| 3 | Staging live; Keycloak, email and secrets; observability |
| 4 | Backups and restore drill; AI go-live on staging; penetration test starts |
| 5 | Pen-test fixes; production built from the same Terraform; launch runbook |
| 6 | Production smoke test; first customer onboarded |

## 6. Go-live checklist

- [ ] Production licence key pair generated; public key in the release build; private key stored offline in two places.
- [ ] Images built and pushed by CI; staging and production run the same tags.
- [ ] Migrations run as a release step; the runtime role is confirmed non-superuser with RLS.
- [ ] Every secret is fresh and in the secrets manager; no laptop values reused.
- [ ] Keycloak production realm: MFA for admins, admin console private.
- [ ] Real SMTP with SPF, DKIM and DMARC.
- [ ] Health checks, central logs, error tracking and alerts live.
- [ ] Backups automatic; restore drill done and timed.
- [ ] Penetration test done; critical and high findings fixed.
- [ ] PDPL documents and the AI data-transfer decision signed off.
- [ ] AI key, routing, spend cap and live evaluations done.
- [ ] Native Arabic review of the screens done.
- [ ] Product name "Project 3D AI" everywhere ("Bina" removed from the screens).
- [ ] Smoke test passes on production; rollback tested once on staging.

## 7. Costs to quote

Infrastructure prices depend on the provider chosen in section 2, so they are not estimated here. Once the provider is chosen, quote monthly costs for:
- the VMs (2 app plus 1 worker), managed PostgreSQL with a standby, storage and traffic, the load balancer and WAF, logs and backups;
- the staging environment;
- the penetration test, as a one-off;
- AI usage, which depends on volume and is capped in the AI console.
