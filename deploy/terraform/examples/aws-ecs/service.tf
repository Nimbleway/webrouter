data "aws_region" "current" {}

locals {
  database_url = { WEB_ROUTER_GATEWAY_DATABASE_URL = aws_secretsmanager_secret_version.database_url.secret_arn }
  secrets      = merge(local.database_url, var.vendor_secret_arns, { WEB_ROUTER_GATEWAY_MASTER_KEY = var.master_key_secret_arn })
  ecs_tasks = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRole", Principal = { Service = "ecs-tasks.amazonaws.com" } }]
  })
  logs = { logDriver = "awslogs", options = {
    awslogs-group         = aws_cloudwatch_log_group.this.name
    awslogs-region        = data.aws_region.current.region
    awslogs-stream-prefix = "gateway"
  } }
}

resource "aws_cloudwatch_log_group" "this" {
  name              = "/webrouter-gateway"
  retention_in_days = 30
}

# ECS uses this role to pull the image, write the logs and read the secrets.
resource "aws_iam_role" "execution" {
  name_prefix        = "webrouter-gateway-execution-"
  assume_role_policy = local.ecs_tasks
}

resource "aws_iam_role_policy_attachment" "execution" {
  role       = aws_iam_role.execution.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}

resource "aws_iam_role_policy" "secrets" {
  role = aws_iam_role.execution.id
  policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "secretsmanager:GetSecretValue", Resource = values(local.secrets) }]
  })
}

# The Gateway's own role. It needs no AWS access except for ECS Exec.
resource "aws_iam_role" "task" {
  name_prefix        = "webrouter-gateway-task-"
  assume_role_policy = local.ecs_tasks
}

resource "aws_iam_role_policy" "exec" {
  count = var.admin_shell ? 1 : 0
  role  = aws_iam_role.task.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{ Effect = "Allow", Resource = "*", Action = [
      "ssmmessages:CreateControlChannel", "ssmmessages:CreateDataChannel",
      "ssmmessages:OpenControlChannel", "ssmmessages:OpenDataChannel",
    ] }]
  })
}

resource "aws_ecs_cluster" "this" {
  name = "webrouter-gateway"
  configuration {
    execute_command_configuration {
      logging = "NONE" # the admin commands print keys; the default would copy them to CloudWatch
    }
  }
}

resource "aws_ecs_task_definition" "this" {
  family                   = "webrouter-gateway"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = 512
  memory                   = 1024
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.task.arn
  container_definitions = jsonencode([
    {
      name             = "migrate"
      image            = var.image
      command          = ["migrate"]
      essential        = false
      secrets          = [for name, arn in local.database_url : { name = name, valueFrom = arn }]
      logConfiguration = local.logs
    },
    {
      name         = "gateway"
      image        = var.image
      command      = ["up"]
      essential    = true
      dependsOn    = [{ containerName = "migrate", condition = "SUCCESS" }]
      portMappings = [{ containerPort = 4000 }]
      environment = [
        # Only the load balancer has addresses in these subnets that can reach port 4000.
        { name = "WEB_ROUTER_GATEWAY_CLIENT_IP_MODE", value = "forwarded" },
        { name = "WEB_ROUTER_GATEWAY_TRUSTED_PROXIES", value = join(",", [for subnet in data.aws_subnet.public : subnet.cidr_block]) },
      ]
      secrets     = [for name, arn in local.secrets : { name = name, valueFrom = arn }]
      stopTimeout = 30 # a stop can take the Gateway a little over 20 seconds
      # ECS Exec wants an init process. Changing it with the switch also starts a new task, which Exec needs.
      linuxParameters  = { initProcessEnabled = var.admin_shell }
      logConfiguration = local.logs
    },
  ])
}

resource "aws_ecs_service" "this" {
  name                              = "gateway"
  cluster                           = aws_ecs_cluster.this.id
  task_definition                   = aws_ecs_task_definition.this.arn
  launch_type                       = "FARGATE"
  desired_count                     = 1
  enable_execute_command            = var.admin_shell
  health_check_grace_period_seconds = 120
  wait_for_steady_state             = true
  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }
  network_configuration {
    subnets         = var.private_subnet_ids
    security_groups = [aws_security_group.gateway.id]
  }
  load_balancer {
    target_group_arn = aws_lb_target_group.data.arn
    container_name   = "gateway"
    container_port   = 4000
  }
  depends_on = [aws_lb_listener.https, aws_iam_role_policy.secrets, aws_iam_role_policy.exec, aws_iam_role_policy_attachment.execution]
}

# Point the Gateway's domain name here with a CNAME or alias record.
output "load_balancer_dns_name" {
  value = aws_lb.this.dns_name
}
