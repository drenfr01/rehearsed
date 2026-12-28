variable "project_id" {
  description = "GCP project ID hosting Rehearsed infrastructure."
  type        = string
}

variable "region" {
  description = "GCP region for Cloud Run services and jobs."
  type        = string
  default     = "us-central1"
}

variable "environment" {
  description = "Target deployment environment (staging or production)."
  type        = string

  validation {
    condition     = contains(["staging", "production"], var.environment)
    error_message = "environment must be either \"staging\" or \"production\"."
  }
}

variable "backend_image" {
  description = "Artifact Registry container image URI for the backend."
  type        = string
}

variable "cloud_sql_connection_name" {
  description = "Cloud SQL instance connection name (project:region:instance)."
  type        = string
}

variable "cloud_run_service_name" {
  description = "Base name for the Cloud Run backend service and migration job."
  type        = string
  default     = "rehearsed-backend"
}

variable "cloud_run_service_account_email" {
  description = "Runtime IAM service account email for Cloud Run service and migration job."
  type        = string
}

variable "allowed_origins" {
  description = "Explicit CORS allowed origins for the backend (wildcard '*' is forbidden when credentials are enabled)."
  type        = list(string)

  validation {
    condition     = length(var.allowed_origins) > 0 && !contains(var.allowed_origins, "*")
    error_message = "allowed_origins must contain at least one explicit origin and must not include \"*\"."
  }
}

variable "postgres_db" {
  description = "PostgreSQL database name."
  type        = string
  default     = "rehearsed"
}

variable "postgres_user" {
  description = "PostgreSQL user name."
  type        = string
  default     = "postgres"
}

variable "postgres_password_secret" {
  description = "Secret Manager secret ID storing the PostgreSQL password."
  type        = string
}

variable "jwt_secret_key_secret" {
  description = "Secret Manager secret ID storing the JWT signing key (>= 32 chars)."
  type        = string
}

variable "enable_migration_job" {
  description = "Provision the pre-deploy Alembic migration Cloud Run Job. Complete docs/runbooks/alembic-baseline-cutover.md before executing against existing staging or production databases."
  type        = bool
  default     = true
}

variable "artifacts_bucket_name" {
  description = "Optional explicit GCS bucket name for private ADK/whiteboard artifacts. Defaults to '<project_id>-rehearsed-artifacts-<environment>'."
  type        = string
  default     = ""
}

variable "artifacts_bucket_location" {
  description = "Optional GCS location for the artifacts bucket. Defaults to var.region so artifacts stay co-located with Cloud Run."
  type        = string
  default     = ""
}

variable "artifacts_retention_days" {
  description = "Retention TTL in days before artifact objects are automatically deleted for IRB/FERPA hygiene."
  type        = number
  default     = 365

  validation {
    condition     = var.artifacts_retention_days >= 1 && floor(var.artifacts_retention_days) == var.artifacts_retention_days
    error_message = "artifacts_retention_days must be a positive integer."
  }
}
