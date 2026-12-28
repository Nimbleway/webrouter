locals {
  # Each variable the Gateway reads from a secret, with the version it gets.
  secrets = merge(var.vendor_secrets, {
    WEB_ROUTER_GATEWAY_MASTER_KEY = { secret = var.master_key_secret, version = "1" }
    WEB_ROUTER_GATEWAY_DATABASE_URL = {
      secret  = google_secret_manager_secret.database_url.secret_id
      version = google_secret_manager_secret_version.database_url.version
    }
  })
}

# gateway.yaml holds no secret, but Secret Manager is how Cloud Run mounts a file.
resource "google_secret_manager_secret" "config" {
  secret_id = "webrouter-gateway-config"
  replication {
    auto {}
  }
}

resource "google_secret_manager_secret_version" "config" {
  secret      = google_secret_manager_secret.config.id
  secret_data = file("${path.module}/gateway.yaml")
  lifecycle {
    create_before_destroy = true
  }
}

resource "google_service_account" "this" {
  account_id = "webrouter-gateway"
}

resource "google_project_iam_member" "database" {
  project = var.project
  role    = "roles/cloudsql.client"
  member  = google_service_account.this.member
}

resource "google_secret_manager_secret_iam_member" "read" {
  # One grant for each secret, so a secret keeps its grant when another variable reads it.
  for_each  = toset(concat([for source in local.secrets : source.secret], [google_secret_manager_secret.config.secret_id]))
  secret_id = each.value
  role      = "roles/secretmanager.secretAccessor"
  member    = google_service_account.this.member
}

resource "google_cloud_run_v2_service" "this" {
  name                 = "webrouter-gateway"
  location             = var.region
  deletion_protection  = false # the service holds no data; the database has its own protection
  invoker_iam_disabled = true  # callers send the Gateway's virtual keys, not Google identities
  scaling {
    min_instance_count = 1 # with cpu_idle = false, the background worker runs with no traffic
  }
  template {
    service_account = google_service_account.this.email
    timeout         = "360s" # above timeouts.call_seconds plus limits.wait_seconds
    scaling {
      max_instance_count = 1 # each instance keeps its own rate limits
    }
    containers {
      image   = var.image
      command = ["sh", "-c", "webrouter-gateway migrate && exec webrouter-gateway up"]
      ports {
        container_port = 4000
      }
      resources {
        limits   = { cpu = "1", memory = "1Gi" }
        cpu_idle = false
      }
      startup_probe {
        period_seconds    = 10
        failure_threshold = 30
        http_get {
          path = "/readyz"
        }
      }
      liveness_probe {
        http_get {
          path = "/healthz"
        }
      }
      env {
        name  = "WEB_ROUTER_GATEWAY_CONFIG"
        value = "/etc/webrouter-gateway/gateway.yaml"
      }
      dynamic "env" {
        for_each = local.secrets
        content {
          name = env.key
          value_source {
            secret_key_ref {
              secret  = env.value.secret
              version = env.value.version
            }
          }
        }
      }
      volume_mounts {
        name       = "config"
        mount_path = "/etc/webrouter-gateway"
      }
      volume_mounts {
        name       = "cloudsql"
        mount_path = "/cloudsql"
      }
    }
    volumes {
      name = "config"
      secret {
        secret = google_secret_manager_secret.config.secret_id
        items {
          path    = "gateway.yaml"
          version = google_secret_manager_secret_version.config.version # a new version starts a new revision
        }
      }
    }
    volumes {
      name = "cloudsql"
      cloud_sql_instance {
        instances = [google_sql_database_instance.this.connection_name]
      }
    }
  }
  depends_on = [google_project_iam_member.database, google_secret_manager_secret_iam_member.read, google_sql_database.this, google_sql_user.this]
}

output "url" {
  value = google_cloud_run_v2_service.this.uri
}

# What the Cloud SQL Auth Proxy connects to.
output "database_connection_name" {
  value = google_sql_database_instance.this.connection_name
}
