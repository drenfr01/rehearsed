locals {
  optional_secret_env_vars = {
    for k, v in {
      GEMINI_LIVE_API_KEY   = var.gemini_live_api_key_secret
      LANGFUSE_PUBLIC_KEY   = var.langfuse_public_key_secret
      LANGFUSE_SECRET_KEY   = var.langfuse_secret_key_secret
      RESEARCH_SUBJECT_SALT = var.research_subject_salt_secret
    } : k => v if length(trimspace(v)) > 0
  }
}

resource "google_cloud_run_v2_service" "backend" {
  name     = "${var.cloud_run_service_name}-${var.environment}"
  location = var.region

  depends_on = [google_storage_bucket_iam_member.cloud_run_artifacts_object_admin]

  template {
    service_account = var.cloud_run_service_account_email
    timeout         = "3600s"

    scaling {
      min_instance_count = var.min_instance_count
      max_instance_count = var.max_instance_count
    }

    volumes {
      name = "cloudsql"
      cloud_sql_instance {
        instances = [var.cloud_sql_connection_name]
      }
    }

    containers {
      image = var.backend_image

      ports {
        container_port = 8080
      }

      volume_mounts {
        name       = "cloudsql"
        mount_path = "/cloudsql"
      }

      env {
        name  = "APP_ENV"
        value = var.environment
      }
      env {
        name  = "APP_VERSION"
        value = var.app_version
      }
      env {
        name  = "ORCHESTRATOR_BACKEND"
        value = "adk"
      }
      env {
        name  = "ALLOWED_ORIGINS"
        value = join(",", var.allowed_origins)
      }
      env {
        name  = "GOOGLE_CLOUD_PROJECT"
        value = var.project_id
      }
      env {
        name  = "GOOGLE_CLOUD_LOCATION"
        value = var.google_cloud_location
      }
      env {
        name  = "GEMINI_LIVE_BACKEND"
        value = var.gemini_live_backend
      }
      env {
        name  = "GEMINI_LIVE_MODEL"
        value = var.gemini_live_model
      }
      env {
        name  = "GEMINI_LIVE_LOCATION"
        value = var.gemini_live_location
      }
      env {
        name  = "MODEL_ARMOR_TEMPLATE"
        value = var.model_armor_template
      }
      env {
        name  = "MAX_TURNS_PER_SESSION"
        value = tostring(var.max_turns_per_session)
      }
      env {
        name  = "MAX_SESSION_TOTAL_TOKENS"
        value = tostring(var.max_session_total_tokens)
      }
      env {
        name  = "GCS_ARTIFACTS_BUCKET"
        value = google_storage_bucket.artifacts.name
      }
      env {
        name  = "POSTGRES_HOST"
        value = var.cloud_sql_connection_name
      }
      env {
        name  = "POSTGRES_DB"
        value = var.postgres_db
      }
      env {
        name  = "POSTGRES_USER"
        value = var.postgres_user
      }
      env {
        name = "POSTGRES_PASSWORD"
        value_source {
          secret_key_ref {
            secret  = var.postgres_password_secret
            version = "latest"
          }
        }
      }
      env {
        name = "JWT_SECRET_KEY"
        value_source {
          secret_key_ref {
            secret  = var.jwt_secret_key_secret
            version = "latest"
          }
        }
      }

      dynamic "env" {
        for_each = local.optional_secret_env_vars
        content {
          name = env.key
          value_source {
            secret_key_ref {
              secret  = env.value
              version = "latest"
            }
          }
        }
      }
    }
  }
}
