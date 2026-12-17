variable "project_id" {
  description = "Target Google Cloud project ID for ScopeGuard deployment."
  type        = string
}

variable "region" {
  description = "Primary Google Cloud region for Vertex AI Agent Engine and storage."
  type        = string
  default     = "us-central1"
}

variable "environment" {
  description = "Deployment environment label (dev, staging, prod)."
  type        = string
  default     = "dev"

  validation {
    condition     = contains(["dev", "staging", "prod"], var.environment)
    error_message = "environment must be one of: dev, staging, prod."
  }
}

variable "gemini_api_key_secret_name" {
  description = "Secret Manager secret ID storing optional Gemini API key (value added out-of-band)."
  type        = string
  default     = "scopeguard-gemini-api-key"
}

variable "enable_vertex_ai_search" {
  description = "Provision a Vertex AI Search datastore for synthetic SOW clause retrieval."
  type        = bool
  default     = true
}
