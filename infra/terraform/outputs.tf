output "migration_job_name" {
  description = "Name of the pre-deploy Alembic migration Cloud Run Job."
  value       = var.enable_migration_job ? google_cloud_run_v2_job.alembic_migrate[0].name : null
}

output "migration_job_execute_command" {
  description = "gcloud command to run Alembic migrations before rolling out a new backend revision."
  value = (
    var.enable_migration_job
    ? "gcloud run jobs execute ${google_cloud_run_v2_job.alembic_migrate[0].name} --region=${var.region} --wait"
    : null
  )
}

output "backend_service_uri" {
  description = "URL of the Cloud Run backend service."
  value       = google_cloud_run_v2_service.backend.uri
}

output "allowed_origins" {
  description = "Configured explicit CORS origins wired to the backend service."
  value       = var.allowed_origins
}

output "artifacts_bucket_name" {
  description = "Name of the private IAM-only GCS bucket storing ADK and whiteboard artifacts."
  value       = google_storage_bucket.artifacts.name
}

output "artifacts_bucket_url" {
  description = "Canonical gs:// URL of the private artifacts bucket."
  value       = google_storage_bucket.artifacts.url
}
