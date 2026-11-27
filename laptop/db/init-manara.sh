#!/bin/sh
# Laptop database roles: the runtime role bina_app and Keycloak's own role and database.
# Runs by itself on an empty db-data volume (docker-entrypoint-initdb.d), and again from
# `manara.ps1 setup` and `up` (docker compose exec db sh /docker-entrypoint-initdb.d/...), so it
# must be idempotent: it creates what is missing and resets the passwords from the environment.
# bina_app must not own tables, be a superuser or bypass RLS (same as db/init/01-roles.sql).
set -eu

psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
  -v app_pw="$BINA_APP_DB_PASSWORD" -v kc_pw="$KC_DB_PASSWORD" <<'SQL'
SELECT 'CREATE ROLE bina_app LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE'
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'bina_app') \gexec
SELECT format('ALTER ROLE bina_app PASSWORD %L', :'app_pw') \gexec
SELECT 'CREATE ROLE keycloak LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE'
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'keycloak') \gexec
SELECT format('ALTER ROLE keycloak PASSWORD %L', :'kc_pw') \gexec
SELECT 'CREATE DATABASE keycloak OWNER keycloak'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'keycloak') \gexec
SQL
