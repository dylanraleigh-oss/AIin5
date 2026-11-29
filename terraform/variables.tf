variable "project_id" {
  description = "Target Google Cloud project ID for TrialMatch Ops synthetic deployment."
  type        = string
}

variable "region" {
  description = "Primary Google Cloud region (e.g., us-central1)."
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

variable "cloud_sql_tier" {
  description = "Cloud SQL PostgreSQL tier for persistent ADK DatabaseSessionService."
  type        = string
  default     = "db-f1-micro"
}

variable "enable_vertex_search_datastore" {
  description = "Whether to provision a Vertex AI Search datastore for synthetic trial protocols."
  type        = bool
  default     = true
}

variable "container_image" {
  description = "Optional Artifact Registry container image URI for Cloud Run deployment."
  type        = string
  default     = ""
}
