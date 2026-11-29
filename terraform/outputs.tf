output "runtime_service_account_email" {
  description = "Least-privilege service account email for the TrialMatch Ops runtime."
  value       = google_service_account.agent_runtime.email
}

output "protocols_bucket_name" {
  description = "GCS bucket storing synthetic clinical trial protocol documents."
  value       = google_storage_bucket.protocols_corpus.name
}

output "vertex_search_datastore_id" {
  description = "Vertex AI Search datastore ID (if enabled)."
  value = (
    var.enable_vertex_search_datastore
    ? google_discovery_engine_data_store.trial_protocols[0].data_store_id
    : null
  )
}

output "session_db_connection_name" {
  description = "Cloud SQL PostgreSQL connection name for ADK DatabaseSessionService."
  value       = google_sql_database_instance.sessions.connection_name
}

output "secret_manager_ids" {
  description = "Secret Manager resource IDs provisioned for runtime injection."
  value = {
    gemini_api_key = google_secret_manager_secret.gemini_api_key.id
    session_db_url = google_secret_manager_secret.session_db_url.id
  }
}
