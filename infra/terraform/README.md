# Rehearsed Terraform Infrastructure

Bootstrap IaC for the Cloud Run backend service, the private IAM-only GCS
artifacts bucket (`uniform_bucket_level_access = true`,
`public_access_prevention = "enforced"`, retention lifecycle rules, and
`GCS_ARTIFACTS_BUCKET` wiring), and the race-free pre-deploy Alembic migration
Cloud Run Job.

## Pre-Cutover Gate (Existing Databases)

Before executing `alembic_migrate` against an **existing** staging or production
database that was originally created with `SQLModel.metadata.create_all()`,
complete the one-time cutover runbook:

- [docs/runbooks/alembic-baseline-cutover.md](../../docs/runbooks/alembic-baseline-cutover.md)

Failure to stamp existing databases first will cause `alembic upgrade head` to
abort with `DuplicateTable`.

## Deployment Order

> **Note:** `cloud_run.tf` is a PR 1b bootstrap configuration. Remaining runtime
> settings (such as Langfuse secrets and production scaling tuning) are
> finalized in PR 10—do not route live production traffic to the
> Terraform-managed Cloud Run service until those settings are wired.

1. Build and push the backend image (`backend/Dockerfile`).
2. Update `backend_image` in your environment `.tfvars` (gitignored) and run
   `terraform apply`.
3. Execute the migration job and wait for completion:
   ```bash
   gcloud run jobs execute rehearsed-backend-migrate-<env> --region=us-central1 --wait
   ```
4. Route traffic to the newly deployed Cloud Run service revision once runtime
   configuration is complete.

## Local Validation

```bash
cd infra/terraform
terraform fmt -check -recursive
terraform init -backend=false
terraform validate
```
