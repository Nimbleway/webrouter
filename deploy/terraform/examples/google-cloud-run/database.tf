# Read for each run and passed on through write-only arguments, so it is in no plan or state file.
ephemeral "google_secret_manager_secret_version" "database_password" {
  secret = var.database_password_secret
}

resource "google_sql_database_instance" "this" {
  name                = "webrouter-gateway"
  database_version    = "POSTGRES_17"
  deletion_protection = true
  settings {
    edition = "ENTERPRISE"
    tier    = "db-g1-small"
    ip_configuration {
      ipv4_enabled = true # for Google's connectors, which check IAM; no network may connect directly
      ssl_mode     = "ENCRYPTED_ONLY"
    }
    backup_configuration {
      enabled = true
    }
    final_backup_config {
      enabled        = true
      retention_days = 30
    }
  }
}

# Teardown deletes the instance with everything in it. PostgreSQL would refuse to drop these two one by one.
resource "google_sql_database" "this" {
  name            = "gateway"
  instance        = google_sql_database_instance.this.name
  deletion_policy = "ABANDON"
}

resource "google_sql_user" "this" {
  name                = "gateway"
  instance            = google_sql_database_instance.this.name
  password_wo         = ephemeral.google_secret_manager_secret_version.database_password.secret_data
  password_wo_version = 1
  deletion_policy     = "ABANDON"
}

resource "google_secret_manager_secret" "database_url" {
  secret_id = "webrouter-gateway-database-url"
  replication {
    auto {}
  }
}

# Cloud Run puts the database's socket in /cloudsql and encrypts what goes through it.
resource "google_secret_manager_secret_version" "database_url" {
  secret = google_secret_manager_secret.database_url.id
  secret_data_wo = format("postgresql://gateway:%s@/gateway?unix_sock=/cloudsql/%s/.s.PGSQL.5432",
  ephemeral.google_secret_manager_secret_version.database_password.secret_data, google_sql_database_instance.this.connection_name)
  secret_data_wo_version = 1 # raise it when the password changes
  lifecycle {
    create_before_destroy = true
  }
}
