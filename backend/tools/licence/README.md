# Bina vendor licence tool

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
2. **Ask the customer for their tenant id.** The customer's admin finds it on the Licence
   screen. A licence only works for the tenant it names.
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
