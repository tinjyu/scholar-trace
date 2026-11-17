#!/bin/sh
# Runs once when the PostgreSQL volume is first created: add the separate
# database used by the evaluation runner (scripts/run_cases.py, --db scholar_trace_c).
set -eu
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<SQL
CREATE DATABASE scholar_trace_c OWNER "$POSTGRES_USER";
SQL
