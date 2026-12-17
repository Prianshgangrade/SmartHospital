#!/bin/sh
# Initialize all 11 isolated databases (one per stateful component) inside PostgreSQL container startup.
set -eu

APP_PW="${PG_APP_PASSWORD:-$POSTGRES_PASSWORD}"

for db in identity patient doctor_staff appointment emr lab pharmacy billing bed_ward notification orchestrator; do
  role="${db}_app"
  psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres <<EOSQL
    DO \$do\$
    BEGIN
      IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '${role}') THEN
        CREATE ROLE "${role}" LOGIN PASSWORD '${APP_PW}';
      END IF;
    END
    \$do\$;
    SELECT 'CREATE DATABASE "${db}" OWNER "${role}"'
    WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = '${db}')\gexec
    GRANT ALL PRIVILEGES ON DATABASE "${db}" TO "${POSTGRES_USER}";
    GRANT ALL PRIVILEGES ON DATABASE "${db}" TO "${role}";
EOSQL
done
