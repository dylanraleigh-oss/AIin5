# ==============================================================================
# TrialMatch Ops — Google Cloud Infrastructure as Code (Terraform)
# Provisions APIs, least-privilege IAM, Secret Manager, GCS protocol corpus,
# Vertex AI Search datastore, persistent Cloud SQL sessions DB, and Cloud Run.
# ==============================================================================

locals {
  name_prefix = "trialmatch-ops-${var.environment}"

  required_apis = toset([
    "aiplatform.googleapis.com",
    "secretmanager.googleapis.com",
    "dlp.googleapis.com",
    "cloudtrace.googleapis.com",
    "logging.googleapis.com",
    "discoveryengine.googleapis.com",
    "sqladmin.googleapis.com",
    "run.googleapis.com",
    "artifactregistry.googleapis.com",
  ])

  runtime_sa_roles = toset([
    "roles/aiplatform.user",
    "roles/secretmanager.secretAccessor",
    "roles/dlp.user",
    "roles/cloudtrace.agent",
    "roles/logging.logWriter",
    "roles/discoveryengine.viewer",
    "roles/cloudsql.client",
  ])
}

# 1. Enable required Google Cloud APIs
resource "google_project_service" "required" {
  for_each           = local.required_apis
  project            = var.project_id
  service            = each.value
  disable_on_destroy = false
}

# 2. Dedicated least-privilege Service Account for the ADK runtime
resource "google_service_account" "agent_runtime" {
  account_id   = "${local.name_prefix}-sa"
  display_name = "TrialMatch Ops ADK Runtime Service Account (${var.environment})"
  depends_on   = [google_project_service.required]
}

resource "google_project_iam_member" "agent_runtime_roles" {
  for_each = local.runtime_sa_roles
  project  = var.project_id
  role     = each.value
  member   = "serviceAccount:${google_service_account.agent_runtime.email}"
}

# 3. Secret Manager containers (secret versions are populated out-of-band; never in HCL)
resource "google_secret_manager_secret" "gemini_api_key" {
  secret_id = "trialmatch-gemini-api-key"

  replication {
    auto {}
  }

  depends_on = [google_project_service.required]
}

resource "google_secret_manager_secret" "session_db_url" {
  secret_id = "trialmatch-session-db-url"

  replication {
    auto {}
  }

  depends_on = [google_project_service.required]
}

# 4. GCS Bucket for synthetic clinical trial protocol documents
resource "google_storage_bucket" "protocols_corpus" {
  name                        = "${var.project_id}-${local.name_prefix}-protocols"
  location                    = var.region
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = var.environment == "dev"

  versioning {
    enabled = true
  }

  depends_on = [google_project_service.required]
}

resource "google_storage_bucket_iam_member" "protocols_reader" {
  bucket = google_storage_bucket.protocols_corpus.name
  role   = "roles/storage.objectViewer"
  member = "serviceAccount:${google_service_account.agent_runtime.email}"
}

# 5. Optional Vertex AI Search Datastore for semantic protocol retrieval
resource "google_discovery_engine_data_store" "trial_protocols" {
  count                       = var.enable_vertex_search_datastore ? 1 : 0
  location                    = "global"
  data_store_id               = "${local.name_prefix}-protocols-ds"
  display_name                = "TrialMatch Ops Synthetic Protocols (${var.environment})"
  industry_vertical           = "GENERIC"
  content_config              = "CONTENT_REQUIRED"
  solution_types              = ["SOLUTION_TYPE_SEARCH"]
  create_advanced_site_search = false

  depends_on = [google_project_service.required]
}

# 6. Persistent Cloud SQL PostgreSQL for ADK DatabaseSessionService
resource "google_sql_database_instance" "sessions" {
  name                = "${local.name_prefix}-sessions-pg"
  database_version    = "POSTGRES_16"
  region              = var.region
  deletion_protection = var.environment == "prod"

  settings {
    tier = var.cloud_sql_tier

    backup_configuration {
      enabled = true
    }

    ip_configuration {
      ipv4_enabled = true
      ssl_mode     = "ENCRYPTED_ONLY"
    }
  }

  depends_on = [google_project_service.required]
}

resource "google_sql_database" "adk_sessions" {
  name     = "trialmatch_sessions"
  instance = google_sql_database_instance.sessions.name
}

# 7. Artifact Registry repository for agent container builds
resource "google_artifact_registry_repository" "agent_images" {
  location      = var.region
  repository_id = "${local.name_prefix}-images"
  format        = "DOCKER"
  description   = "Container images for TrialMatch Ops ADK service."
  depends_on    = [google_project_service.required]
}

# 8. Optional Cloud Run service (deployed when container_image is provided)
resource "google_cloud_run_v2_service" "trialmatch_service" {
  count    = var.container_image != "" ? 1 : 0
  name     = local.name_prefix
  location = var.region
  ingress  = "INGRESS_TRAFFIC_INTERNAL_LOAD_BALANCER"

  template {
    service_account = google_service_account.agent_runtime.email

    containers {
      image = var.container_image

      env {
        name  = "GOOGLE_CLOUD_PROJECT"
        value = var.project_id
      }
      env {
        name  = "GOOGLE_CLOUD_LOCATION"
        value = "global"
      }
      env {
        name  = "TRIALMATCH_FAST_MODEL"
        value = "gemini-3.5-flash-lite"
      }
      env {
        name  = "TRIALMATCH_REASONING_MODEL"
        value = "gemini-4-neon"
      }
      env {
        name  = "GOOGLE_GENAI_USE_VERTEXAI"
        value = "TRUE"
      }
      env {
        name  = "TRIALMATCH_ENABLE_CLOUD_DLP"
        value = "TRUE"
      }
      env {
        name  = "TRIALMATCH_ENABLE_CLOUD_TRACE"
        value = "TRUE"
      }
      env {
        name  = "SESSION_DB_URL_SECRET_ID"
        value = google_secret_manager_secret.session_db_url.secret_id
      }
      env {
        name = "TRIALMATCH_VERTEX_SEARCH_DATASTORE_ID"
        value = (
          var.enable_vertex_search_datastore
          ? google_discovery_engine_data_store.trial_protocols[0].data_store_id
          : ""
        )
      }
    }
  }

  depends_on = [google_project_service.required]
}
