# Project 3D AI vendor licence tool

For the vendor only. It is not part of the release image. It needs no `.env`, no database and no
network. Run it from `backend/` (on Windows hosts that block compiled wheels, run it in Docker
the way the backend tests do).

## Procedure

1. **One-time: create a signing key.** Do this on an offline machine.
   `python -m tools.licence keygen --out /secure/offline/dir --key-id prod-1`
   This writes `prod-1-private.pem` (mode 0600) and `prod-1-public.pem`, and refuses to
   overwrite either. Keep the private key offline and backed up. Never commit it, email it or
   put it on a build or CI machine. Paste the public key into `RELEASE_KEYS` in
   `app/licensing/keys.py` and ship a release that trusts it.
2. **Get the customer's tenant id.** On premise, the `install` command prints
   `Tenant id: <uuid>` and the customer sends it to you. For SaaS, take it from the customer's
   row in the `tenants` table of the SaaS deployment. A licence only works for the tenant it
   names.
3. **Issue the licence.**
   `python -m tools.licence issue --private-key /secure/offline/dir/prod-1-private.pem --key-id prod-1 --tenant <TENANT-UUID> --customer "Acme Contracting" --edition saas --mode pooled --modules notices_claims,pmo --seats 10 --starts 2026-01-01 --ends 2026-12-31 --out acme.bina-licence`
   - `--mode per_module` takes counts per module: `--modules notices_claims=5,pmo=2` (no `--seats`).
   - `--grace-days` defaults to 30. `--licence-id` defaults to a new UUID. `--issued-at` defaults to now (UTC).
   - Without `--out` the file goes to stdout.
4. **Check it.** `python -m tools.licence inspect acme.bina-licence --public-key /secure/offline/dir/prod-1-public.pem`
   prints the payload and `signature: valid | invalid | not checked`.
5. **Send the `.bina-licence` file** to the customer. It is signed, not secret. They upload it on
   the Licence screen (SaaS) or with the upload CLI (on premise).

Exit codes: 0 is OK, 2 is a usage or validation error (one line, never key material).

## Key rotation

To start signing with a new key, run `keygen` with a new `--key-id` (for example `prod-2`), add
its public key to `RELEASE_KEYS` *next to* the old one, and ship that release before you issue
any licence with the new key. Keep every old key id in `RELEASE_KEYS` until every licence signed
with it has expired (its `ends_on` plus grace has passed) and has been replaced. Removing a key id
silently invalidates every stored licence signed with it: on the next load those rows no longer
verify and the tenant drops to "no licence". Never reuse a key id for a different key.
