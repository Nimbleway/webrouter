terraform {
  required_version = ">= 1.11" # write-only arguments, in OpenTofu and in Terraform
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.75"
    }
  }
}
