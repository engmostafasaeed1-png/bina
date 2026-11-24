# Licensing operations

Bina runs only with a signed licence file (`.bina-licence`). The vendor issues files with the
vendor tool (`tools/licence`); a deployment accepts a file only when its tenant id and edition
match. Every upload, accepted or refused, is written to the audit log.

## On-premise first run

Prerequisites: `BINA_EDITION=on_premise`, the database migrated, Keycloak running with the `bina`
realm, and one Keycloak user (with a verified email) who will be the first admin.
`KEYCLOAK_ADMIN` and `KEYCLOAK_ADMIN_PASSWORD` (the Keycloak master-realm admin) must be set in the
environment of the command. They are read from the environment only and are never printed.

```
python -m app.licensing install --name "Acme Contracting" --country SA --admin-email owner@acme.example
```

- It refuses unless `BINA_EDITION=on_premise`.
- It creates the tenant row (through `BINA_DATABASE_OWNER_URL`, because the runtime role can only
  read tenants), sets the user's `tenant_id` attribute and gives the user the `admin` realm role.
- It refuses, and changes nothing, if the user is already mapped to a tenant that is not in this database.
- It is safe to re-run. If a run fails after the tenant was created, it prints the tenant id and
  tells you to run the same command again; the re-run adds whatever is missing (the attribute or
  the admin role) and exits 0 only when both are in place. If the attribute update fails, the new
  tenant row is removed again, so nothing is left behind.
- If a tenant already exists it prints that id and exits 0 without creating another. Pass `--new`
  to create an additional tenant on purpose.
- It prints `Tenant id: <uuid>`. Send this id to your Bina vendor to receive your licence file.

Once the file arrives, the admin uploads it under Settings, Licence in the web app (or the operator
uses the command below).

## SaaS operator upload

The operator stores a licence file for a customer tenant without signing in as that customer:

```
python -m app.licensing upload --tenant <tenant-uuid> path/to/customer.bina-licence
```

The command runs as the actor `operator:cli`, so the audit log shows who accepted the file. It
prints the accepted licence and any warnings (for example unknown modules that were ignored). A
refused file prints `Licence refused: <code>` and exits 2 (for example `wrong_tenant`,
`wrong_edition`, `not_newer`, `duplicate_licence_id`, or a signature or format code); the refusal is
audited as `licence.refused`.

The database settings (`BINA_DATABASE_URL`, `BINA_EDITION`, and the rest) must be those of the
deployment the licence is for.

## Renewal

A renewal is a new licence file for the same tenant with a later `issued_at`. Upload it the same
way, as an admin in the web app or with the `upload` command. Upload it before the current licence
ends: a renewal that starts on or before the day after the current one ends leaves no gap, and the
expiry warning emails stop. A file that is not newer than every stored licence is refused
(`not_newer`).
