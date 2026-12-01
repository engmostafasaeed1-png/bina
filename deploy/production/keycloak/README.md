# Keycloak in production

Keycloak runs on both app VMs (`docker-compose.app.yml`), against the managed `keycloak` database. The two nodes form one Infinispan cluster through JDBC_PING over that database. Each node publishes ports 7800 and 57800 on its private address for the other node.

## The realm

The production realm is the laptop kit's file, `laptop/keycloak/realm-manara.json`. There is no second copy that could drift from it. It holds:

- no users;
- placeholders that Keycloak fills from the container's environment at import:
  - `${MANARA_ORIGIN}`: the redirect URIs and web origin of `bina-web`;
  - `${BINA_DIRECTORY_CLIENT_SECRET}` and `${MANARA_PROVISIONING_CLIENT_SECRET}`: the two confidential clients.

`scripts/deploy.sh --sync-kit` copies the file to each VM, at `/opt/manara/kit/laptop/keycloak/realm-manara.json`. `MANARA_REALM_FILE` overrides that path.

### Import on the first start

`--import-realm` imports the file **only when the realm does not exist yet**. Later starts leave the stored realm alone. Changing the file or `MANARA_ORIGIN` afterwards therefore changes nothing: make the change with kcadm instead (see below).

On the very first start of an environment, start Keycloak on **app VM 1 alone**: run `node.sh app up` there first. Wait until it is healthy, then start app VM 2. Otherwise both nodes would try to import the realm at the same time.

### Production policies: `scripts/keycloak-harden.sh`

The realm file keeps the laptop's settings. Production adds stricter ones on top with kcadm, from `keycloak/harden-realm.sh`. The script is idempotent. Run it on one app VM:

```sh
sudo /opt/manara/kit/deploy/production/scripts/keycloak-harden.sh                   # after the first start
sudo /opt/manara/kit/deploy/production/scripts/keycloak-harden.sh --otp-for-admins  # after each onboarding
```

It sets the following:

| Setting | Value |
|---|---|
| Password policy (both realms) | 12 to 128 characters; not the username or email; not one of the last 5 passwords |
| Brute-force protection (both realms) | after 5 failures, wait 1 minute, rising to at most 15 minutes; quick-login check; no permanent lockout |
| Events | sign-in and admin events stored for 90 days |
| `sslRequired` | `external`. The ELB terminates TLS and Keycloak sees `X-Forwarded-Proto: https` through Caddy. |
| TOTP policy (manara) | 6 digits, 30 seconds |

With `--otp-for-admins`, it also adds the *Configure OTP* required action for every holder of the `admin` or `platform_owner` realm role who has no OTP yet. That covers the platform owner and every company admin. They enrol at their next sign-in. From then on, Keycloak's default browser flow asks them for the code at every sign-in.

The CLI accepts passwords of 8 or more characters, but the realm now requires 12. Give new users initial passwords of at least 12 characters, or Keycloak refuses them.

### MFA for all admins, enforced by the flow (optional, stronger)

`--otp-for-admins` only covers the admins that exist when it runs. To enforce OTP by role for every future admin as well, set up the flow below once, through kcadm or the admin console over a tunnel:

1. Copy the `browser` flow to `browser-mfa`.
2. In its *Conditional OTP* sub-flow, replace the condition *User configured* with *Condition - user role* for `admin`. Add a second condition sub-flow for `platform_owner`.
3. Bind `browser-mfa` as the realm's browser flow.

Test it on staging before production.

## Admin access

- **The admin console and admin API are not public.** Caddy answers 404 for everything under `/auth` except `/auth/realms/manara/*`, `/auth/resources/*` and `/auth/robots.txt`. `scripts/smoke.sh` checks this after every deployment.
- **Day-to-day administration** uses kcadm inside the container, as on the laptop. Use an SSH session to an app VM; a bastion or VPN is the only way in:

  ```sh
  docker exec -it $(docker ps -qf label=com.docker.compose.service=keycloak) bash
  /opt/keycloak/bin/kcadm.sh config credentials --server http://127.0.0.1:8080/auth --realm master --user <admin> --config /tmp/kc.cfg
  # kcadm asks for the password; or export KC_CLI_PASSWORD first. Remove /tmp/kc.cfg when done.
  ```

- **Port 8180** is each app VM's Keycloak HTTP port. It listens on the VM's private address, and its security group admits only the worker VM(s), which need the user-directory API. Do not open it to anything else.
- **Bootstrap admin.** `KC_BOOTSTRAP_ADMIN_*` creates a temporary master-realm admin on the first start. Replace it after the first start:
  1. Create a named admin in the master realm: `kcadm.sh create users -r master ...`.
  2. Give it the `admin` role, then set its password (`kcadm.sh set-password`, prompted).
  3. Delete the bootstrap user.
  4. Store the new admin's credentials in CSMS.

  After that, run `keycloak-harden.sh` with `KC_ADMIN_USER=<name>`; it prompts for the password. Keep `KC_BOOTSTRAP_ADMIN_PASSWORD` in `app.env` (a value is required). Keycloak only uses it while the master realm has no admin.
- **Admin console in a browser** is rarely needed. Open an SSH tunnel to port 8180 on an app VM: `ssh -L 8180:<vm-private-ip>:8180 bastion`. The console then redirects to the public hostname, where Caddy blocks it. To use the console over the tunnel, set `--hostname-admin=http://localhost:8180/auth` on Keycloak for the session, then remove it again.

## Changing the public address later

The realm file is imported only once, so an address change must be made in Keycloak itself:

1. Change `bina-web`'s redirect URIs, web origins and post-logout redirect URIs with kcadm. The commands are the same as in `laptop/manara.ps1` (`Get-KcadmAddressScript`).
2. Then change `MANARA_ORIGIN` in `app.env` and `worker.env`.
3. Redeploy.
