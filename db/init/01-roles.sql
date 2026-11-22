-- Dev-only. Runs once, on an empty db-data volume (docker-entrypoint-initdb.d).
-- bina_app is the runtime role: it must not own tables, be a superuser or bypass RLS.
-- The password is a fixed dev value; keep it in sync with BINA_APP_DB_PASSWORD in .env.
CREATE ROLE bina_app LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE PASSWORD 'dev-app-password';
