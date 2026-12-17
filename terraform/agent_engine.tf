# Optional Vertex AI Search datastore for synthetic SOW clause retrieval,
# paired with Vertex AI Agent Engine deployment via `adk deploy agent_engine`
# or `agent-starter-pack`.

resource "google_discovery_engine_data_store" "synthetic_sows" {
  count                       = var.enable_vertex_ai_search ? 1 : 0
  project                     = var.project_id
  location                    = "global"
  data_store_id               = "scopeguard-synthetic-sows-${var.environment}"
  display_name                = "ScopeGuard Synthetic SOWs (${var.environment})"
  industry_vertical           = "GENERIC"
  content_config              = "CONTENT_REQUIRED"
  solution_types              = ["SOLUTION_TYPE_SEARCH"]
  create_advanced_site_search = false

  depends_on = [google_project_service.scopeguard_apis]
}
