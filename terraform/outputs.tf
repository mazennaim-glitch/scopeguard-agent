output "runtime_service_account_email" {
  description = "Least-privilege service account bound to ScopeGuard."
  value       = google_service_account.scopeguard_runtime.email
}

output "staging_bucket_uri" {
  description = "GCS staging bucket URI for Vertex AI Agent Engine deployments."
  value       = "gs://${google_storage_bucket.agent_engine_staging.name}"
}

output "gemini_api_key_secret_id" {
  description = "Secret Manager resource ID for optional Gemini API key."
  value       = google_secret_manager_secret.gemini_api_key.id
}

output "vertex_search_datastore_id" {
  description = "Provisioned Vertex AI Search datastore ID (when enabled)."
  value       = var.enable_vertex_ai_search ? google_discovery_engine_data_store.synthetic_sows[0].data_store_id : null
}

output "adk_deploy_command" {
  description = "ADK CLI command to deploy ScopeGuard onto Vertex AI Agent Engine."
  value       = "adk deploy agent_engine --project=${var.project_id} --region=${var.region} --staging_bucket=gs://${google_storage_bucket.agent_engine_staging.name} --display_name=scopeguard-${var.environment} scopeguard"
}
