terraform {
  required_version = ">= 1.11" # write-only arguments, in OpenTofu and in Terraform
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 8.12"
    }
  }
}

provider "google" {
  project = var.project
  region  = var.region
}
