resource "aws_ecs_cluster" "service" {
  name = var.name
}

resource "aws_cloudwatch_log_group" "service" {
  name              = "/ecs/${var.name}"
  retention_in_days = 14
}

resource "aws_iam_role" "execution" {
  name = "${var.name}-ecs-execution"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRole"
      Principal = { Service = "ecs-tasks.amazonaws.com" }
    }]
  })
}

resource "aws_iam_role_policy" "execution" {
  role = aws_iam_role.execution.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["ecr:GetAuthorizationToken"]
        Resource = "*"
      },
      {
        Effect   = "Allow"
        Action   = ["ecr:BatchCheckLayerAvailability", "ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer"]
        Resource = aws_ecr_repository.service.arn
      },
      {
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = "${aws_cloudwatch_log_group.service.arn}:log-stream:app/*"
      },
      {
        Effect   = "Allow"
        Action   = ["secretsmanager:GetSecretValue"]
        Resource = distinct(values(var.secret_arns))
      }
    ]
  })
}

resource "aws_ecs_task_definition" "service" {
  family                   = var.name
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = 1024
  memory                   = 2048
  execution_role_arn       = aws_iam_role.execution.arn
  skip_destroy             = true
  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = "X86_64"
  }
  container_definitions = jsonencode([{
    name         = "app"
    image        = "${aws_ecr_repository.service.repository_url}@${var.image_digest}"
    essential    = true
    portMappings = [{ containerPort = 8000, protocol = "tcp" }]
    stopTimeout  = 60
    environment  = [for name, value in var.environment : { name = name, value = value }]
    secrets      = [for name, arn in var.secret_arns : { name = name, valueFrom = arn }]
    logConfiguration = {
      logDriver = "awslogs"
      options = {
        awslogs-group         = aws_cloudwatch_log_group.service.name
        awslogs-region        = "eu-west-3"
        awslogs-stream-prefix = "app"
      }
    }
  }])

  lifecycle {
    create_before_destroy = true

    precondition {
      condition     = length(setintersection(keys(var.environment), keys(var.secret_arns))) == 0
      error_message = "A runtime variable cannot be declared as both plain configuration and a secret reference."
    }
    precondition {
      condition     = var.desired_count == 0 || var.image_digest != "sha256:0000000000000000000000000000000000000000000000000000000000000000"
      error_message = "Publish an image before starting the service."
    }
  }
}

resource "aws_ecs_service" "service" {
  name                               = var.name
  cluster                            = aws_ecs_cluster.service.id
  task_definition                    = aws_ecs_task_definition.service.arn
  desired_count                      = var.desired_count
  launch_type                        = "FARGATE"
  platform_version                   = "1.4.0"
  health_check_grace_period_seconds  = 120
  deployment_minimum_healthy_percent = 100
  deployment_maximum_percent         = 200
  wait_for_steady_state              = true
  enable_execute_command             = false
  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }

  network_configuration {
    assign_public_ip = true
    subnets          = values(aws_subnet.public)[*].id
    security_groups  = [aws_security_group.task.id]
  }
  load_balancer {
    target_group_arn = aws_lb_target_group.service.arn
    container_name   = "app"
    container_port   = 8000
  }

  depends_on = [
    aws_lb_listener.https,
    aws_iam_role_policy.execution,
    aws_vpc_security_group_egress_rule.task_to_https,
    aws_vpc_security_group_ingress_rule.edge_to_task,
    aws_vpc_security_group_egress_rule.edge_to_task,
    aws_vpc_security_group_ingress_rule.task_to_database,
    aws_vpc_security_group_egress_rule.task_to_database,
  ]
}
