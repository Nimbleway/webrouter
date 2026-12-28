# `tofu test` with a mocked provider: no Google Cloud account, no credentials, nothing created.
mock_provider "google" {
  mock_resource "google_secret_manager_secret_version" {
    defaults = { version = "7" }
  }
  mock_resource "google_service_account" {
    defaults = { member = "serviceAccount:webrouter-gateway@example.iam.gserviceaccount.com" }
  }
}

variables {
  project        = "example"
  region         = "europe-west1"
  image          = "europe-west1-docker.pkg.dev/example/webrouter/webrouter-gateway:test"
  vendor_secrets = { EXA_API_KEY = { secret = "exa", version = "3" } }
}

run "keeps_the_database_password_out_of_state" {
  assert {
    condition     = google_sql_user.this.password == null
    error_message = "the state holds the database password"
  }
  assert {
    condition     = google_secret_manager_secret_version.database_url.secret_data == null
    error_message = "the state holds the database URL"
  }
}

run "keeps_the_database_closed" {
  assert {
    condition = alltrue([for ip in google_sql_database_instance.this.settings[0].ip_configuration :
    ip.ssl_mode == "ENCRYPTED_ONLY" && length(ip.authorized_networks) == 0])
    error_message = "a network reaches the database directly, or without encryption"
  }
}

run "tears_down_with_the_instance" {
  assert {
    condition     = google_sql_user.this.deletion_policy == "ABANDON" && google_sql_database.this.deletion_policy == "ABANDON"
    error_message = "teardown drops a user that still owns tables, which PostgreSQL refuses"
  }
}

run "keeps_one_instance_working_with_no_traffic" {
  assert {
    condition = (google_cloud_run_v2_service.this.scaling[0].min_instance_count == 1
    && google_cloud_run_v2_service.this.template[0].containers[0].resources[0].cpu_idle == false)
    error_message = "the background worker stops when there is no traffic"
  }
  assert {
    condition     = google_cloud_run_v2_service.this.template[0].scaling[0].max_instance_count == 1
    error_message = "a second instance would keep its own rate limits"
  }
}

run "gives_the_service_its_secrets" {
  assert {
    condition = { for env in google_cloud_run_v2_service.this.template[0].containers[0].env :
      env.name => env.value_source[0].secret_key_ref[0].version if length(env.value_source) > 0 } == {
      EXA_API_KEY = "3", WEB_ROUTER_GATEWAY_DATABASE_URL = "7", WEB_ROUTER_GATEWAY_MASTER_KEY = "1"
    }
    error_message = "a secret is missing, or at another version than the one asked for"
  }
  assert {
    condition = (toset([for grant in google_secret_manager_secret_iam_member.read : grant.secret_id])
    == toset(["exa", "webrouter-gateway-config", "webrouter-gateway-database-url", "webrouter-gateway-master-key"]))
    error_message = "the service cannot read a secret it needs, or can read one it does not"
  }
}

run "keeps_access_to_the_old_master_key_during_a_key_change" {
  variables {
    master_key_secret = "webrouter-gateway-master-key-2"
    vendor_secrets    = { OLD_MASTER_KEY = { secret = "webrouter-gateway-master-key" } }
  }
  assert {
    condition     = contains(keys(google_secret_manager_secret_iam_member.read), "webrouter-gateway-master-key")
    error_message = "the grant on the old key is replaced, so the running instance can lose its access"
  }
}
