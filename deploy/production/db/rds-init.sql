-- Manara on Huawei Cloud RDS for PostgreSQL 16: roles, databases and pgvector. Run ONCE per
-- environment, before the first `scripts/migrate.sh`, as the RDS administrator `root` (it has
-- CREATEROLE and CREATEDB but is not a superuser). Safe to run again: it creates what is missing
-- and resets the passwords from the environment.
--
-- How (from an app VM, which reaches RDS on the private network; psql 15 or later for \getenv):
--
--   export PGPASSWORD BINA_OWNER_DB_PASSWORD BINA_APP_DB_PASSWORD KC_DB_PASSWORD   # values from CSMS
--   docker run --rm -i -e PGPASSWORD -e BINA_OWNER_DB_PASSWORD -e BINA_APP_DB_PASSWORD \
--     -e KC_DB_PASSWORD -v "$PWD/rds-init.sql:/rds-init.sql:ro" postgres:16 \
--     psql "host=<rds-private-ip> port=5432 user=root dbname=postgres sslmode=require" \
--     -v ON_ERROR_STOP=1 -f /rds-init.sql
--
-- (Set the variables with `read -rs NAME` so the values stay out of the shell history; unset
-- them afterwards.) The passwords are read with \getenv: never on a command line, never in a file.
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
-- Part 1, as root in database postgres: roles and databases.
-- ============================================================================================

-- PostgreSQL 16: the creator of a role gets only ADMIN on it. With this, root may also SET ROLE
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
-- Part 3, ONE TIME, as root in database bina: the pgvector extension.
-- ============================================================================================
-- Huawei RDS does not allow CREATE EXTENSION for vector; its control_extension function, called
-- by root, does. Migration 0001 then finds the extension in place and goes on. If this line
-- fails, check that the instance runs the latest PostgreSQL 16 minor version (pgvector support)
-- and that you are connected as root.
SELECT control_extension('create', 'vector')
WHERE NOT EXISTS (SELECT FROM pg_extension WHERE extname = 'vector');

SELECT extname, extversion FROM pg_extension WHERE extname = 'vector';
