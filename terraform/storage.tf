resource "google_storage_bucket" "agent_engine_staging" {
  name                        = "${var.project_id}-scopeguard-staging-${var.environment}"
  location                    = var.region
  project                     = var.project_id
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = var.environment != "prod"

  versioning {
    enabled = true
  }

  lifecycle_rule {
    condition {
      age = 30
    }
    action {
      type = "Delete"
    }
  }

  labels = {
    app         = "scopeguard"
    environment = var.environment
    managed_by  = "terraform"
  }

  depends_on = [google_project_service.scopeguard_apis]
}

resource "google_storage_bucket_iam_member" "staging_bucket_admin" {
  bucket = google_storage_bucket.agent_engine_staging.name
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${google_service_account.scopeguard_runtime.email}"
}
