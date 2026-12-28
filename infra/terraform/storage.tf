locals {
  artifacts_bucket_name = (
    var.artifacts_bucket_name != ""
    ? var.artifacts_bucket_name
    : "${var.project_id}-rehearsed-artifacts-${var.environment}"
  )
  artifacts_bucket_location = (
    var.artifacts_bucket_location != ""
    ? var.artifacts_bucket_location
    : var.region
  )
}

resource "google_storage_bucket" "artifacts" {
  name                        = local.artifacts_bucket_name
  location                    = local.artifacts_bucket_location
  storage_class               = "STANDARD"
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = var.environment != "production"

  versioning {
    enabled = true
  }

  lifecycle_rule {
    action {
      type = "Delete"
    }
    condition {
      age = var.artifacts_retention_days
    }
  }

  lifecycle_rule {
    action {
      type = "Delete"
    }
    condition {
      days_since_noncurrent_time = 30
    }
  }

  lifecycle_rule {
    action {
      type = "AbortIncompleteMultipartUpload"
    }
    condition {
      age = 7
    }
  }

  labels = {
    app         = "rehearsed"
    environment = var.environment
    purpose     = "adk-artifacts"
  }
}

resource "google_storage_bucket_iam_member" "cloud_run_artifacts_object_admin" {
  bucket = google_storage_bucket.artifacts.name
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${var.cloud_run_service_account_email}"
}

