locals {
  shared_db_env = {
    APP_ENV       = var.environment
    POSTGRES_HOST = var.cloud_sql_connection_name
    POSTGRES_DB   = var.postgres_db
    POSTGRES_USER = var.postgres_user
  }

  shared_db_secret_env = {
    POSTGRES_PASSWORD = var.postgres_password_secret
  }
}
