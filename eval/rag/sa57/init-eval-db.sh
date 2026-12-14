#!/bin/bash
set -euo pipefail

psql -v ON_ERROR_STOP=1 \
  --username "$POSTGRES_USER" \
  --dbname "$POSTGRES_DB" \
  --set=app_user="$APP_DB_USER" \
  --set=app_password="$APP_DB_PASSWORD" \
  --set=eval_db="$RAG_EVAL_DB_NAME" <<'EOSQL'
SELECT format(
  'CREATE ROLE %I WITH LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE',
  :'app_user', :'app_password'
) \gexec
SELECT format('CREATE DATABASE %I OWNER %I', :'eval_db', :'app_user') \gexec
EOSQL

psql -v ON_ERROR_STOP=1 \
  --username "$POSTGRES_USER" \
  --dbname "$RAG_EVAL_DB_NAME" \
  -c 'CREATE EXTENSION IF NOT EXISTS vector;'
