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

## Production Tuning Notes

- **Study-Window Warm Instances (`min_instance_count`):** Keep `min_instance_count = 0`
  in idle staging environments to minimize spend; set `min_instance_count = 1`
  during active classroom or IRB study windows to eliminate cold starts.
- **Vertex AI Endpoint (`google_cloud_location` vs. `gemini_live_location`):**
  Standard classroom turns default to `google_cloud_location = "global"` for
  broadest Gemini availability and lower queueing, while regional endpoints such
  as `"us-central1"` can be selected if strict data residency is required.
  Benchmark p50/p95 turn latency with the Golden Eval suite before switching.
  1-on-1 Gemini Live on Vertex AI always uses a separate regional location
  (`gemini_live_location = "us-central1"`).
- **Optional Secret Manager Bindings:** Populate `research_subject_salt_secret`
  (strongly recommended in production for IRB-safe HMAC pseudonymization),
  `langfuse_public_key_secret`, `langfuse_secret_key_secret`, and
  `gemini_live_api_key_secret` (when `gemini_live_backend = "ai_studio"`).
  Empty secret IDs are omitted automatically via `dynamic "env"`.
- **Session Cost Caps:** `max_turns_per_session` (default `50`) and
  `max_session_total_tokens` (default `250000`) cap both Classroom SSE turns
  (`429 Too Many Requests`) and 1-on-1 Live sessions (`session_ended` + close `4008`).
- **GCS Retention Verification:** Verify `artifacts_retention_days` (default
  `365`) matches your IRB protocol's data retention schedule after `terraform apply`:
  ```bash
  gcloud storage buckets describe gs://<bucket-name> --format="yaml(iamConfiguration,lifecycle)"
  ```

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
4. Route traffic to the newly deployed Cloud Run service revision.
5. Deploy the Angular 22 SPA to App Engine using `frontend/app.yaml` (serving
   from `dist/frontend/browser` including `/worklets/` static AudioWorklet JS).

## Local Validation

```bash
cd infra/terraform
terraform fmt -check -recursive
terraform init -backend=false
terraform validate
```
