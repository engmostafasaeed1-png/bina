# Project 3D AI on this laptop

The laptop run kit: Project 3D AI for customer demos and proofs of concept, on one HTTPS address on
the local network. Everything runs in Docker (project `manara-laptop`, its own volumes; the dev
stack in the repo root is never touched). Only Caddy's port 443 is published.

| Path | What it is |
|---|---|
| `https://<address>/` | the app (Next.js production build) |
| `https://<address>/api` | the API (Caddy routes it straight to the api container) |
| `https://<address>/auth` | Keycloak, realm `manara` (its admin console is blocked from the network) |
| `https://<address>/config.json` | sign-in settings the app reads at runtime |
| `https://<address>/manara-ca.crt` | Caddy's local CA certificate, for customer devices |

## Before you start

- Docker Desktop is installed and running.
- About 3 GB of free memory for the containers (close other heavy apps before a session).
- Run the commands from the repo root in PowerShell:

  ```powershell
  powershell -ExecutionPolicy Bypass -File laptop\manara.ps1 <command>
  ```

## First time: `setup`

`setup` asks for:

- the address customers type: by default `<this computer's name>.local` (mDNS), or the laptop's IP;
- your email and password (the platform owner's account: AI settings and the companies
  console, no company access);
- one password for the three demo users. They sign in with their emails: `demo-admin@manara.local`,
  `demo-planner@manara.local` and `demo-viewer@manara.local`.

It then generates `laptop\.env.local` (all secrets: database, Keycloak, S3, the client
secrets and the key that encrypts the stored AI key), builds the images, creates the
databases, runs the migrations, starts everything, creates the accounts and offers to add
the firewall rule. The secrets are never printed. `laptop\.env.local` is git-ignored: keep it,
because the database, Keycloak and the stored AI key only work with these values. Running
`setup` again keeps the secrets.

Then load the demo company:

```powershell
powershell -ExecutionPolicy Bypass -File laptop\manara.ps1 demo seed
```

## Every day

| Command | Does |
|---|---|
| `up` (`up --build` after a code update) | starts everything, runs migrations, waits until healthy |
| `down` | stops everything; the data stays in the volumes |
| `status` | health of each service, the URL to share, the build (a **dev build**: development licences only, not for production), and a red warning when the network or a Docker firewall rule exposes Project 3D AI beyond Private networks |
| `logs [service]` | follows the logs, e.g. `logs api` |
| `demo seed` / `demo reset [--force]` | seeds the demo company, or wipes and seeds it again (refused, with nothing changed, unless the worker is up and healthy) |
| `company list`, `company create --name N --admin-email E [--country SA]`, `company user add ...`, `company wipe ...` | passed to `python -m app.platform` |
| `owner create --email E`, `demo-users` | the same CLI |

Passwords are asked for at a prompt (or read from stdin with `--password-stdin`). They are
never command-line arguments. `setup --non-interactive --address A --owner-email E --secrets-file F`
(F holds `OWNER_PASSWORD=` and `DEMO_PASSWORD=` lines) runs without prompts, for scripts and the
smoke test (`SMOKE.md`); it never touches the firewall.

## Customer devices

Devices on the same Wi-Fi or LAN open `https://<address>`. On the first visit they either:

- install the CA certificate from `https://<address>/manara-ca.crt` (also saved as
  `laptop\.state\manara-ca.crt`) as a trusted root certificate, or
- accept the browser's warning.

The firewall rule (`firewall`, also offered by `setup`) allows TCP 443 inbound on **Private**
networks only; Windows asks for administrator approval. That rule only adds: Windows lets a
connection in when **any** allow rule matches, and Docker Desktop (`com.docker.backend`) is what
listens on 443. An allow rule for Docker Desktop on the Public (or Any) profile makes Project 3D AI
reachable on every network, café, hotel and guest Wi-Fi included. So:

- set the Wi-Fi network to Private;
- in Windows Defender Firewall (`wf.msc`, Inbound Rules), limit any Docker Desktop allow rule to
  Private;
- `status` and `up` warn in red when the active network is Public or a Docker Desktop allow
  rule covers Public or Any. They only read the rules and never change one.

`MANARA_BIND_IP` (optional, a line in `laptop\.env.local`) is the address Caddy publishes 443
on. The default `0.0.0.0` serves every interface; `MANARA_BIND_IP=127.0.0.1` keeps Project 3D AI on
this laptop only, whatever the network or the firewall rules. Run `up` after changing it.

The stack's Docker network is fixed so the API can trust Caddy's `X-Forwarded-For` (the bid
submission route counts requests per caller): subnet `172.30.241.0/24`, containers get
addresses from `172.30.241.128/25`, and Caddy has `172.30.241.10`. If that subnet clashes with
a network the laptop uses, set all three in `laptop\.env.local` (Caddy's address inside the
subnet and outside the range) and run `up`:

```
MANARA_NET_SUBNET=10.213.7.0/24
MANARA_NET_RANGE=10.213.7.128/25
MANARA_CADDY_IP=10.213.7.10
```

`up` (and every command that starts the stack) sees when the existing network differs, says
so, and recreates the containers once with `docker compose down`; the volumes, and so the
data, stay.

## Changing the address

```powershell
powershell -ExecutionPolicy Bypass -File laptop\manara.ps1 address 192.168.1.20
```

It rewrites `.env.local`, the Caddy config and `config.json`, updates the Keycloak hostname
and the app's redirect URIs (through `kcadm` inside the Keycloak container), and restarts what
needs it. No frontend rebuild. Customer devices that installed the CA keep trusting it.

## Backups

```powershell
powershell -ExecutionPolicy Bypass -File laptop\manara.ps1 backup
powershell -ExecutionPolicy Bypass -File laptop\manara.ps1 restore 2026-11-27_183000
```

`backup` asks for a passphrase at a prompt. There is no `-Passphrase` parameter, because it
would land in the process list and the PowerShell history. The passphrase is not stored, and
without it the backup cannot be restored. It writes `D:\ManaraBackups\<date>_<time>\` with
four parts:

| File | Holds |
|---|---|
| `env.local.mbk` | `laptop\.env.local`: every secret, so a restore onto a fresh setup works |
| `bina.dump.mbk` | the `bina` database |
| `keycloak.dump.mbk` | the `keycloak` database (users and their passwords) |
| `s3-data.tar.mbk` | the object storage files |

Each part is AES-256-GCM in 1 MiB chunks, with a key derived from the passphrase by scrypt
(`db/manara_backup.py`). The data streams from `pg_dump` and `tar`, so no plaintext copy is
written anywhere. The app pauses for the copy.

`restore` first authenticates every chunk of every part while Project 3D AI keeps running. A wrong
passphrase, a changed byte, or a missing or swapped part changes nothing. Then it asks you to
type `RESTORE` and replaces **all** current data and `laptop\.env.local` with the backup. This
laptop keeps its own address and backup folder. The backup folder is `MANARA_BACKUP_ROOT` in
`.env.local`.

To decrypt one part by hand, in any Python with `cryptography`, with the passphrase in
`MANARA_BACKUP_PASSPHRASE`:
`python3 laptop/db/manara_backup.py decrypt --part bina.dump < bina.dump.mbk > bina.dump`.

## Memory

Limits per container (`Get-MemoryBudget` in `manara.ps1`; a test keeps the compose file equal):

| keycloak | db | api | worker | cli (one-off) | frontend | s3 | caddy | mail | total |
|---|---|---|---|---|---|---|---|---|---|
| 768 MB (heap 512) | 512 | 384 | 384 | 384 | 256 | 256 | 64 | 64 | 3072 MB |

## Security notes

- The api and worker never get the database owner's URL or the user-provisioning secret; only
  the one-off `cli` container does, with the development licence key mounted read-only.
- Under `/auth`, Caddy passes only the `manara` realm, `/auth/resources/*` and
  `/auth/robots.txt` to Keycloak. Everything else returns 404, including the admin console and
  the `master` realm, and so does any path with `;`, encoded separators or dot segments.
- Passwords never appear on a command line, on the host or in a container: psql reads them
  with `\getenv`, kcadm with `KC_CLI_PASSWORD`, the CLIs from stdin, and backups from the
  environment.
- Arguments for `company ...`, `owner ...` and `demo ...` travel to the container as JSON in an
  environment variable, so quotes in a company name cannot split them.
- Windows may ask whether Docker Desktop may accept connections. Allow it on **Private**
  networks only, never Public: an allow on Public opens Project 3D AI on every network, whatever the
  kit's own rule says (see Customer devices). Or cancel: the kit's rule opens 443 for Private.
- The mail container (reminder emails) is not reachable from outside Docker.

## Tests

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -Command "Invoke-Pester laptop\tests"
docker compose -f laptop/docker-compose.laptop.yml --env-file laptop/.env.local --profile cli config -q
```

Without `--env-file` the compose file refuses to render, because every secret is required.
The backup encryption has its own pytest tests, `laptop/tests/test_manara_backup.py`, which
run in Linux.

The Pester tests cover the pure functions of `manara.ps1` and run on the Pester 3.4 that ships
with Windows PowerShell 5.1.
