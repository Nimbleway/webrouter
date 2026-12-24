# `tofu test` with a mocked provider: no AWS account, no credentials, nothing created.
mock_provider "aws" {
  mock_data "aws_subnet" {
    defaults = { vpc_id = "vpc-0123456789abcdef0", cidr_block = "10.0.0.0/24" }
  }
  mock_resource "aws_iam_role" {
    defaults = { arn = "arn:aws:iam::123456789012:role/mock" }
  }
  mock_resource "aws_lb" {
    defaults = { arn = "arn:aws:elasticloadbalancing:us-east-1:123456789012:loadbalancer/app/mock/0123456789abcdef" }
  }
  mock_resource "aws_lb_listener" {
    defaults = { arn = "arn:aws:elasticloadbalancing:us-east-1:123456789012:listener/app/mock/0123456789abcdef/0123456789abcdef" }
  }
  mock_resource "aws_lb_target_group" {
    defaults = { arn = "arn:aws:elasticloadbalancing:us-east-1:123456789012:targetgroup/mock/0123456789abcdef" }
  }
  mock_resource "aws_ecs_task_definition" {
    defaults = { arn = "arn:aws:ecs:us-east-1:123456789012:task-definition/mock:1" }
  }
  mock_resource "aws_secretsmanager_secret_version" {
    defaults = { secret_arn = "arn:aws:secretsmanager:us-east-1:123456789012:secret:database-url" }
  }
}

variables {
  image                        = "123456789012.dkr.ecr.us-east-1.amazonaws.com/webrouter-gateway:test"
  public_subnet_ids            = ["subnet-1", "subnet-2"]
  private_subnet_ids           = ["subnet-3", "subnet-4"]
  certificate_arn              = "arn:aws:acm:us-east-1:123456789012:certificate/mock"
  master_key_secret_arn        = "arn:aws:secretsmanager:us-east-1:123456789012:secret:master-key"
  database_password_secret_arn = "arn:aws:secretsmanager:us-east-1:123456789012:secret:database-password"
}

run "keeps_the_database_password_out_of_state" {
  assert {
    condition     = aws_db_instance.this.password == null && aws_db_instance.this.password_wo == null
    error_message = "the state holds the database password"
  }
  assert {
    condition     = aws_secretsmanager_secret_version.database_url.secret_string_wo == null
    error_message = "the state holds the database URL"
  }
}

run "closes_the_admin_shell" {
  variables { admin_shell = false }
  assert {
    condition     = !aws_ecs_service.this.enable_execute_command && length(aws_iam_role_policy.exec) == 0
    error_message = "admin_shell = false leaves ECS Exec open"
  }
}
