data "aws_subnet" "public" {
  for_each = toset(var.public_subnet_ids)
  id       = each.value
}

locals {
  vpc_id = data.aws_subnet.public[var.public_subnet_ids[0]].vpc_id
  # Above the Gateway's timeouts.call_seconds (300 by default) plus its limits.wait_seconds (0 by default),
  # and below its 620-second keep-alive.
  longest_call_seconds = 360
}

resource "aws_security_group" "alb" {
  name_prefix = "webrouter-gateway-alb-"
  vpc_id      = local.vpc_id
  ingress {
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }
  egress {
    from_port   = 4000
    to_port     = 4000
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

# The Gateway and its database: 4000 from the load balancer, 5432 from the Gateway.
resource "aws_security_group" "gateway" {
  name_prefix = "webrouter-gateway-"
  vpc_id      = local.vpc_id
  ingress {
    from_port       = 4000
    to_port         = 4000
    protocol        = "tcp"
    security_groups = [aws_security_group.alb.id]
  }
  ingress {
    from_port = 5432
    to_port   = 5432
    protocol  = "tcp"
    self      = true
  }
  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_lb" "this" {
  name            = "webrouter-gateway"
  subnets         = var.public_subnet_ids
  security_groups = [aws_security_group.alb.id]
  idle_timeout    = local.longest_call_seconds
}

resource "aws_lb_target_group" "data" {
  name        = "webrouter-gateway"
  vpc_id      = local.vpc_id
  target_type = "ip"
  port        = 4000
  protocol    = "HTTP"
  # ECS stops an old task only after this wait, so its open calls can finish.
  deregistration_delay = local.longest_call_seconds
  health_check {
    path = "/readyz"
  }
}

# HTTPS only. The data listener behind it serves no admin route and no metrics.
resource "aws_lb_listener" "https" {
  load_balancer_arn = aws_lb.this.arn
  port              = 443
  protocol          = "HTTPS"
  ssl_policy        = "ELBSecurityPolicy-TLS13-1-2-2021-06"
  certificate_arn   = var.certificate_arn
  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.data.arn
  }
}
