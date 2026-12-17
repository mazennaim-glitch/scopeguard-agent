# Secret Manager container for optional API credentials.
# Never hardcode secret payloads in Terraform; populate securely out-of-band via:
#   printf '%s' "$GEMINI_API_KEY" | gcloud secrets versions add scopeguard-gemini-api-key --data-file=-

resource "google_secret_manager_secret" "gemini_api_key" {
  secret_id = var.gemini_api_key_secret_name
  project   = var.project_id

  labels = {
    app         = "scopeguard"
    environment = var.environment
    managed_by  = "terraform"
  }

  replication {
    auto {}
  }

  depends_on = [google_project_service.scopeguard_apis]
}

resource "google_secret_manager_secret_iam_member" "runtime_secret_accessor" {
  project   = var.project_id
  secret_id = google_secret_manager_secret.gemini_api_key.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.scopeguard_runtime.email}"
}
