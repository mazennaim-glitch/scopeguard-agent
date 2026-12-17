# Structured JSON log-based metrics for Intent vs. Outcome and Guardrail blocks.

resource "google_logging_metric" "tool_intent_count" {
  name        = "scopeguard_tool_intent_count_${var.environment}"
  project     = var.project_id
  description = "Counts structured JSON agent_tool_intent events emitted before tool execution."
  filter      = "jsonPayload.event=\"agent_tool_intent\""

  metric_descriptor {
    metric_kind = "DELTA"
    value_type  = "INT64"
  }

  depends_on = [google_project_service.scopeguard_apis]
}

resource "google_logging_metric" "guardrail_blocks" {
  name        = "scopeguard_guardrail_blocks_${var.environment}"
  project     = var.project_id
  description = "Counts blocked prompt-injection or commercial-privacy guardrail events."
  filter      = "jsonPayload.event=\"user_message_guardrail_evaluated\" AND jsonPayload.allowed=false"

  metric_descriptor {
    metric_kind = "DELTA"
    value_type  = "INT64"
  }

  depends_on = [google_project_service.scopeguard_apis]
}
