resource "google_service_account" "scopeguard_runtime" {
  account_id   = "scopeguard-agent-${var.environment}"
  display_name = "ScopeGuard Agent Runtime (${var.environment})"
  description  = "Least-privilege service account for ScopeGuard ADK multi-agent runtime."
  project      = var.project_id

  depends_on = [google_project_service.scopeguard_apis]
}

locals {
  runtime_roles = toset([
    "roles/aiplatform.user",
    "roles/cloudtrace.agent",
    "roles/discoveryengine.viewer",
    "roles/dlp.user",
    "roles/logging.logWriter",
    "roles/monitoring.metricWriter",
  ])
}

resource "google_project_iam_member" "scopeguard_runtime_roles" {
  for_each = local.runtime_roles
  project  = var.project_id
  role     = each.value
  member   = "serviceAccount:${google_service_account.scopeguard_runtime.email}"
}
