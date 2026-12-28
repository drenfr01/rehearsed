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

variable "min_instance_count" {
  description = "Minimum Cloud Run service instances (set to 1 during active study/classroom windows to avoid cold starts)."
  type        = number
  default     = 0

  validation {
    condition     = var.min_instance_count >= 0 && floor(var.min_instance_count) == var.min_instance_count
    error_message = "min_instance_count must be a non-negative integer."
  }
}

variable "max_instance_count" {
  description = "Maximum Cloud Run service instances."
  type        = number
  default     = 10

  validation {
    condition     = var.max_instance_count >= 1 && floor(var.max_instance_count) == var.max_instance_count
    error_message = "max_instance_count must be a positive integer."
  }
}

variable "google_cloud_location" {
  description = "Vertex AI endpoint location for standard classroom turns ('global' recommended for latest Gemini availability, or a regional endpoint such as 'us-central1' for data residency)."
  type        = string
  default     = "global"
}

variable "gemini_live_backend" {
  description = "Backend for 1-on-1 Gemini Live sessions ('ai_studio' or 'vertexai')."
  type        = string
  default     = "ai_studio"

  validation {
    condition     = contains(["ai_studio", "vertexai"], var.gemini_live_backend)
    error_message = "gemini_live_backend must be either \"ai_studio\" or \"vertexai\"."
  }
}

variable "gemini_live_model" {
  description = "Model identifier for 1-on-1 Gemini Live sessions."
  type        = string
  default     = "gemini-live-1"
}

variable "gemini_live_location" {
  description = "Regional Vertex AI location for 1-on-1 Gemini Live sessions when gemini_live_backend = 'vertexai'."
  type        = string
  default     = "us-central1"
}

variable "model_armor_template" {
  description = "Optional Model Armor template resource path for prompt/response screening."
  type        = string
  default     = ""
}

variable "app_version" {
  description = "Application release identifier recorded on SimulationSession rows and telemetry."
  type        = string
  default     = "prod"
}

variable "max_turns_per_session" {
  description = "Maximum completed turns allowed per simulation session before returning 429 / ending Live."
  type        = number
  default     = 50

  validation {
    condition     = var.max_turns_per_session >= 1 && floor(var.max_turns_per_session) == var.max_turns_per_session
    error_message = "max_turns_per_session must be a positive integer."
  }
}

variable "max_session_total_tokens" {
  description = "Maximum cumulative tokens allowed per simulation session before returning 429 / ending Live."
  type        = number
  default     = 250000

  validation {
    condition     = var.max_session_total_tokens >= 1000 && floor(var.max_session_total_tokens) == var.max_session_total_tokens
    error_message = "max_session_total_tokens must be an integer >= 1000."
  }
}

variable "gemini_live_api_key_secret" {
  description = "Optional Secret Manager secret ID storing GEMINI_LIVE_API_KEY (used when gemini_live_backend = 'ai_studio')."
  type        = string
  default     = ""
}

variable "langfuse_public_key_secret" {
  description = "Optional Secret Manager secret ID storing LANGFUSE_PUBLIC_KEY."
  type        = string
  default     = ""
}

variable "langfuse_secret_key_secret" {
  description = "Optional Secret Manager secret ID storing LANGFUSE_SECRET_KEY."
  type        = string
  default     = ""
}

variable "research_subject_salt_secret" {
  description = "Optional Secret Manager secret ID storing RESEARCH_SUBJECT_SALT for IRB-safe HMAC pseudonymization."
  type        = string
  default     = ""
}
