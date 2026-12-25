variable "project" { type = string }
variable "region" { type = string }

# The Gateway's image in Artifact Registry.
variable "image" { type = string }

# The Secret Manager secrets that hold the master key and the database password. The password goes into a URL
# as it is, so use only letters and digits.
variable "master_key_secret" {
  type    = string
  default = "webrouter-gateway-master-key"
}
variable "database_password_secret" {
  type    = string
  default = "webrouter-gateway-database-password"
}

# Vendor keys: the variable gateway.yaml names, to the secret that holds it. Raise the version to use a new key.
variable "vendor_secrets" {
  type    = map(object({ secret = string, version = optional(string, "1") }))
  default = {}
}
