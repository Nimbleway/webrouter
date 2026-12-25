# The image built from this folder's Dockerfile and pushed to ECR.
variable "image" { type = string }
# Two or more public subnets of one VPC, in different zones, for the load balancer alone.
variable "public_subnet_ids" { type = list(string) }
# Two or more private subnets of that VPC, in different zones, with a NAT route out.
variable "private_subnet_ids" { type = list(string) }
# An issued ACM certificate for the Gateway's domain name.
variable "certificate_arn" { type = string }
# The Secrets Manager secrets that hold the master key and the database password. The password goes into a URL
# as it is, so use only letters and digits.
variable "master_key_secret_arn" { type = string }
variable "database_password_secret_arn" { type = string }

# Vendor keys: the variable gateway.yaml names, to the ARN of the secret that holds it.
variable "vendor_secret_arns" {
  type    = map(string)
  default = {}
}

# ECS Exec, a root shell in the Gateway's container. Turn it off after setup.
variable "admin_shell" {
  type    = bool
  default = true
}
