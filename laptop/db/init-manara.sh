#!/bin/sh
# Laptop database roles: the runtime role bina_app and Keycloak's own role and database.
# Runs by itself on an empty db-data volume (docker-entrypoint-initdb.d), and again from
# `manara.ps1 setup` and `up` (docker compose exec db sh /docker-entrypoint-initdb.d/...), so it
# must be idempotent: it creates what is missing and resets every password from the environment
# (the owner's too, so a restored .env.local takes effect). The passwords are read with psql's
# \getenv, never put on a command line. bina_app must not own tables, be a superuser or bypass
# RLS (same as db/init/01-roles.sql).
set -eu

psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" <<'SQL'
\getenv owner_pw POSTGRES_PASSWORD
\getenv app_pw BINA_APP_DB_PASSWORD
\getenv kc_pw KC_DB_PASSWORD
SELECT format('ALTER ROLE %I PASSWORD %L', current_user, :'owner_pw') \gexec
SELECT 'CREATE ROLE bina_app LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE'
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'bina_app') \gexec
SELECT format('ALTER ROLE bina_app PASSWORD %L', :'app_pw') \gexec
SELECT 'CREATE ROLE keycloak LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE'
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'keycloak') \gexec
SELECT format('ALTER ROLE keycloak PASSWORD %L', :'kc_pw') \gexec
SELECT 'CREATE DATABASE keycloak OWNER keycloak'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'keycloak') \gexec
SQL
