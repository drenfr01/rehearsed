# Alembic Baseline Cutover Runbook (Existing Databases)

**Baseline revision:** `b2b6536faafe` (`baseline schema`)

Existing staging and production Cloud SQL databases were initialized via
`SQLModel.metadata.create_all()` and do **not** have an `alembic_version` table.
Running `alembic upgrade head` blindly against them will fail with
`DuplicateTable`. Follow this one-time cutover procedure for each existing
database **before** enabling the automated pre-deploy Cloud Run Job migration
runner introduced in PR 1b.

## Prerequisites

- `pg_dump` and `psql` installed locally (or in Cloud Shell).
- Cloud SQL Auth Proxy running against the target database, or direct network
  access with credentials in `DATABASE_URL`.
- `uv` synced in `backend/`.

## Procedure

### 1. Take a full pre-cutover backup

```bash
export TARGET_DB_URL="postgresql://<user>:<password>@<host>:<port>/<db>"
pg_dump --format=custom --no-owner --no-privileges \
  --file="backup_$(date +%Y%m%d_%H%M%S).dump" \
  "$TARGET_DB_URL"
```

### 2. Compare the live schema against a fresh baseline-migrated database

1. Dump the target database schema (excluding LangGraph checkpoint tables):

   ```bash
   pg_dump --schema-only --no-owner --no-privileges \
     --exclude-table='checkpoints' \
     --exclude-table='checkpoint_blobs' \
     --exclude-table='checkpoint_writes' \
     --exclude-table='checkpoint_migrations' \
     "$TARGET_DB_URL" > target_schema.sql
   ```

2. Spin up a throwaway local Postgres DB, run `uv run alembic upgrade b2b6536faafe`, and
   dump its schema:

   ```bash
   createdb rehearsed_baseline_ref
   cd backend
   DATABASE_URL="postgresql://postgres:postgres@localhost:5432/rehearsed_baseline_ref" \
     uv run alembic upgrade b2b6536faafe
   pg_dump --schema-only --no-owner --no-privileges \
     --exclude-table='alembic_version' \
     "postgresql://postgres:postgres@localhost:5432/rehearsed_baseline_ref" \
     > baseline_schema.sql
   ```

3. Diff the two dumps:

   ```bash
   diff -u baseline_schema.sql target_schema.sql
   ```

### 3. Reconcile any schema drift before stamping

If the diff shows missing columns, missing indexes, or mismatched types (for
example, legacy redundant `<table>_id_key` unique constraints created by old
`unique=True` primary key definitions), apply the minimal DDL to bring the
target DB into alignment with `baseline_schema.sql`. Do **not** proceed to
stamping until `diff` contains no functional discrepancies.

### 4. Stamp the baseline revision (one-time)

```bash
cd backend
DATABASE_URL="$TARGET_DB_URL" uv run alembic stamp b2b6536faafe
```

### 5. Verify zero drift (and apply any post-baseline migrations)

```bash
cd backend
DATABASE_URL="$TARGET_DB_URL" uv run alembic current
DATABASE_URL="$TARGET_DB_URL" uv run alembic upgrade head
DATABASE_URL="$TARGET_DB_URL" uv run alembic check
```

Expected output:
- Before `upgrade head`, `alembic current` prints `b2b6536faafe`.
- `alembic upgrade head` applies any incremental migrations added after the baseline (starting with the `TIMESTAMP` → `TIMESTAMPTZ` conversion for `sqlmodel 0.0.53` / `asyncpg`).
- `alembic check` exits `0` with `No new upgrade operations detected.`

### 6. Clean up temporary files

Remove `target_schema.sql`, `baseline_schema.sql`, and drop
`rehearsed_baseline_ref`. Store the `.dump` backup in a secure, non-public
location until post-cutover verification is complete.

## Gate for PR 1b Automated Migrations

Do **not** enable the Terraform-managed Cloud Run Job pre-deploy `alembic upgrade head`
runner against staging or production until **both** environments have completed
steps 1–5 above and `alembic check` exits `0`.
