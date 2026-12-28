resource "google_cloud_run_v2_job" "alembic_migrate" {
  count    = var.enable_migration_job ? 1 : 0
  name     = "${var.cloud_run_service_name}-migrate-${var.environment}"
  location = var.region

  template {
    template {
      service_account = var.cloud_run_service_account_email
      max_retries     = 0
      timeout         = "300s"

      volumes {
        name = "cloudsql"
        cloud_sql_instance {
          instances = [var.cloud_sql_connection_name]
        }
      }

      containers {
        image   = var.backend_image
        command = ["alembic"]
        args    = ["upgrade", "head"]

        volume_mounts {
          name       = "cloudsql"
          mount_path = "/cloudsql"
        }

        env {
          name  = "APP_ENV"
          value = var.environment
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
      }
    }
  }
}
