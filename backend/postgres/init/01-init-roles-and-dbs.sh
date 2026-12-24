#!/bin/sh
set -eu

# Provision least-privilege PostgreSQL roles and separate dev/test databases
# for local CampusOS development. Never reuse these local defaults in production.

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<-EOSQL
  DO \$\$
  BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'campusos_migrator') THEN
      CREATE ROLE campusos_migrator
        WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS
        PASSWORD '${CAMPUSOS_MIGRATOR_PASSWORD}';
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'campusos_app') THEN
      CREATE ROLE campusos_app
        WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS
        PASSWORD '${CAMPUSOS_APP_PASSWORD}';
    END IF;
  END
  \$\$;

  ALTER DATABASE ${POSTGRES_DB} OWNER TO campusos_migrator;
  REVOKE ALL ON SCHEMA public FROM PUBLIC;
  GRANT ALL ON SCHEMA public TO campusos_migrator;
  GRANT USAGE ON SCHEMA public TO campusos_app;

  ALTER DEFAULT PRIVILEGES FOR ROLE campusos_migrator IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO campusos_app;
  ALTER DEFAULT PRIVILEGES FOR ROLE campusos_migrator IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO campusos_app;
EOSQL

# Create dedicated disposable test database owned by campusos_migrator
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" -tAc "SELECT 1 FROM pg_database WHERE datname = 'campusos_test'" | grep -q 1 || \
  psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" -c "CREATE DATABASE campusos_test OWNER campusos_migrator;"

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "campusos_test" <<-EOSQL
  REVOKE ALL ON SCHEMA public FROM PUBLIC;
  GRANT ALL ON SCHEMA public TO campusos_migrator;
  GRANT USAGE ON SCHEMA public TO campusos_app;

  ALTER DEFAULT PRIVILEGES FOR ROLE campusos_migrator IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO campusos_app;
  ALTER DEFAULT PRIVILEGES FOR ROLE campusos_migrator IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO campusos_app;
EOSQL
