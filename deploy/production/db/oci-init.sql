-- Manara on OCI Database with PostgreSQL 16: roles, databases and pgvector. Adapted from
-- rds-init.sql (Huawei RDS); the roles, databases and grants are the same. Run ONCE per install,
-- before the first `scripts/migrate.sh`, as the DB system's admin user (Terraform output
-- db_admin_username, default manara_admin). That user is not a superuser; it must hold CREATEROLE
-- and CREATEDB. VERIFY IN THE CONSOLE / with \du before the first run: the admin user's
-- attributes on OCI PostgreSQL, and that the `vector` extension is offered for the DB version.
-- Safe to run again: it creates what is missing and resets the passwords from the environment.
--
-- How (from app VM 1, which reaches the DB on the private network; psql 15 or later for \getenv):
--
--   read -rs PGPASSWORD; read -rs BINA_OWNER_DB_PASSWORD; read -rs BINA_APP_DB_PASSWORD
--   read -rs KC_DB_PASSWORD
--   # (bash) PGPASSWORD = the db-admin-password secret; the others are the passwords inside the
--   # migrate-env, app-env secrets (bina, bina_app, keycloak). All from the install's OCI Vault.
--   export PGPASSWORD BINA_OWNER_DB_PASSWORD BINA_APP_DB_PASSWORD KC_DB_PASSWORD
--   docker run --rm -i -e PGPASSWORD -e BINA_OWNER_DB_PASSWORD -e BINA_APP_DB_PASSWORD \
--     -e KC_DB_PASSWORD -v "$PWD/oci-init.sql:/oci-init.sql:ro" postgres:16 \
--     psql "host=<db_host> port=5432 user=manara_admin dbname=postgres sslmode=require" \
--     -v ON_ERROR_STOP=1 -f /oci-init.sql
--   unset PGPASSWORD BINA_OWNER_DB_PASSWORD BINA_APP_DB_PASSWORD KC_DB_PASSWORD
--
-- The passwords are read with \getenv: never on a command line, never in a file.
--
-- Roles:
--   bina             owner of the tables; runs the migrations and the operator CLIs. CREATEROLE but
--                    not superuser, no BYPASSRLS. Its URL is only in migrate.env.
--   bina_app         the runtime role of the api and the worker: NOSUPERUSER NOBYPASSRLS, owns
--                    nothing, gets DML rights from the migrations. check_runtime_role (app/db.py)
--                    refuses to start the api otherwise.
--   bina_queue, bina_licence_scan, bina_submission
--                    NOLOGIN owners of the four SECURITY DEFINER functions: claim_next_job
--                    (0007) and claim_due_reminders (0012) owned by bina_queue, licence_tenants
--                    (0018) by bina_licence_scan, submission_token_lookup (0034) by
--                    bina_submission. Without a superuser, the migration can hand a function to
--                    one of them only if `bina` may SET ROLE to it and the role has CREATE on
--                    schema public; both are arranged below. `bina` holds these roles without
--                    INHERIT, so it cannot change a function's privileges once it has handed the
--                    function over: the migrations revoke EXECUTE from PUBLIC and grant it to
--                    bina_app first, then change the owner (which keeps the ACL).
--
-- After the first migration, check that PUBLIC cannot run them (no "=X/" entry in proacl):
--   SELECT proname, proowner::regrole, proacl FROM pg_proc
--    WHERE proname IN ('claim_next_job', 'claim_due_reminders', 'licence_tenants',
--                      'submission_token_lookup');
--   Expected: each owned by its role above, proacl = {<owner>=X/<owner>,bina_app=X/<owner>}.
--   keycloak         Keycloak's own role and database.

\set ON_ERROR_STOP 1
\getenv owner_pw BINA_OWNER_DB_PASSWORD
\getenv app_pw BINA_APP_DB_PASSWORD
\getenv kc_pw KC_DB_PASSWORD

-- ============================================================================================
-- Part 1, as the admin user in database postgres: roles and databases.
-- ============================================================================================

-- PostgreSQL 16: the creator of a role gets only ADMIN on it. With this, the admin may also SET ROLE
-- to the roles it creates below, which CREATE DATABASE ... OWNER needs.
SET createrole_self_grant = 'set, inherit';

SELECT 'CREATE ROLE bina LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB CREATEROLE'
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'bina') \gexec
SELECT format('ALTER ROLE bina PASSWORD %L', :'owner_pw') \gexec
-- Any role a later migration creates itself: bina may SET ROLE to it (to hand it a function).
ALTER ROLE bina SET createrole_self_grant = 'set';

SELECT 'CREATE ROLE bina_app LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE'
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'bina_app') \gexec
SELECT format('ALTER ROLE bina_app PASSWORD %L', :'app_pw') \gexec

SELECT format('CREATE ROLE %I NOLOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE', r)
FROM unnest(ARRAY['bina_queue', 'bina_licence_scan', 'bina_submission']) AS r
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = r) \gexec
-- SET (to hand them functions), not INHERIT: bina does not gain their policies.
GRANT bina_queue, bina_licence_scan, bina_submission TO bina WITH INHERIT FALSE, SET TRUE;

SELECT 'CREATE ROLE keycloak LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE'
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'keycloak') \gexec
SELECT format('ALTER ROLE keycloak PASSWORD %L', :'kc_pw') \gexec

SELECT 'CREATE DATABASE bina OWNER bina ENCODING ''UTF8'' TEMPLATE template0'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'bina') \gexec
SELECT 'CREATE DATABASE keycloak OWNER keycloak ENCODING ''UTF8'' TEMPLATE template0'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'keycloak') \gexec

REVOKE CONNECT, TEMPORARY ON DATABASE bina FROM PUBLIC;
GRANT CONNECT ON DATABASE bina TO bina, bina_app;
REVOKE CONNECT, TEMPORARY ON DATABASE keycloak FROM PUBLIC;
GRANT CONNECT ON DATABASE keycloak TO keycloak;

-- ============================================================================================
-- Part 2, in database bina: schema rights for the function owners (as bina, the schema owner).
-- ============================================================================================
\connect bina

SET ROLE bina;
-- Needed for ALTER FUNCTION ... OWNER TO by a non-superuser (the new owner must hold CREATE on
-- the function's schema). They are NOLOGIN: nobody can sign in as them.
GRANT CREATE ON SCHEMA public TO bina_queue, bina_licence_scan, bina_submission;
RESET ROLE;

-- ============================================================================================
-- Part 3, ONE TIME, as the admin user in database bina: the pgvector extension.
-- ============================================================================================
-- OCI PostgreSQL has no control_extension(); the extension is created with plain CREATE
-- EXTENSION. On stock PostgreSQL 16 a non-superuser may create an extension only if it is marked
-- trusted AND the user has CREATE on the database. The admin user is not the owner of database
-- bina (bina is), so:
--   1. bina (the owner, so it has CREATE) grants CREATE on the database to the admin session
--      user, for the fallback below;
--   2. first try as bina: works when the service marks `vector` trusted, and the extension is
--      then owned by the database owner;
--   3. if that is refused (insufficient_privilege: not trusted), try as the admin user, which
--      works when the service lets its admin create allow-listed extensions.
-- Migration 0001 then finds the extension in place and goes on. If both fail: check in the
-- console that pgvector is supported for this DB version, and whether it must first be allowed
-- in the DB system's configuration (Terraform variable db_config_id). VERIFY IN THE CONSOLE.
SET ROLE bina;
GRANT CREATE ON DATABASE bina TO SESSION_USER;
RESET ROLE;

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_extension WHERE extname = 'vector') THEN
        BEGIN
            SET LOCAL ROLE bina;
            CREATE EXTENSION vector;
            RESET ROLE;
        EXCEPTION WHEN insufficient_privilege THEN
            -- The SET LOCAL ROLE was undone with the failed block: this runs as the admin user.
            RAISE NOTICE 'vector is not trusted here; creating it as %', session_user;
            CREATE EXTENSION vector;
        END;
    END IF;
END
$$;

SELECT extname, extversion FROM pg_extension WHERE extname = 'vector';
