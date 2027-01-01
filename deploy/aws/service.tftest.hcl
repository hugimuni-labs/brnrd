mock_provider "aws" {
  mock_data "aws_availability_zones" {
    defaults = { names = ["eu-west-3a", "eu-west-3b", "eu-west-3c"] }
  }
}

variables {
  name               = "synthetic-backend"
  certificate_arn    = "arn:aws:acm:eu-west-3:123456789012:certificate/00000000-0000-0000-0000-000000000000"
  ingress_ipv4_cidrs = ["192.0.2.0/24"]
  postgres_version   = "17"
  environment        = { BRNRD_TELEGRAM_AUTO_WEBHOOK = "0" }
  secret_arns = {
    BRNRD_DATABASE_URL = "arn:aws:secretsmanager:eu-west-3:123456789012:secret:synthetic/db-AbCdEf"
  }
}

run "safe_bootstrap" {
  command = plan
  assert {
    condition     = aws_ecs_service.service.desired_count == 0
    error_message = "Bootstrap must leave application processes stopped."
  }
  assert {
    condition = (
      !aws_db_instance.service.publicly_accessible &&
      aws_db_instance.service.storage_encrypted &&
      aws_db_instance.service.manage_master_user_password &&
      aws_db_instance.service.deletion_protection &&
      aws_db_instance.service.backup_retention_period >= 7
    )
    error_message = "Database must be private, encrypted, recoverable and protected from deletion."
  }
  assert {
    condition     = aws_ecs_service.service.deployment_circuit_breaker[0].rollback
    error_message = "ECS must roll back a failed deployment."
  }
}

run "reject_start_without_image" {
  command = plan
  variables {
    desired_count = 1
  }
  expect_failures = [aws_ecs_task_definition.service]
}

run "reject_plain_database_url" {
  command = plan
  variables {
    environment = { BRNRD_DATABASE_URL = "synthetic" }
  }
  expect_failures = [var.environment]
}

run "reject_public_origin" {
  command = plan
  variables {
    ingress_ipv4_cidrs = ["0.0.0.0/0"]
  }
  expect_failures = [var.ingress_ipv4_cidrs]
}

run "private_shadow" {
  command = plan
  variables {
    deployment_mode    = "shadow"
    name               = "synthetic-shadow"
    certificate_arn    = null
    ingress_ipv4_cidrs = []
    environment        = {}
    desired_count      = 1
    image_digest       = "sha256:1111111111111111111111111111111111111111111111111111111111111111"
    secret_arns = {
      BRNRD_DATABASE_URL = "arn:aws:secretsmanager:eu-west-3:123456789012:secret:synthetic-shadow/db-AbCdEf"
    }
  }

  assert {
    condition = (
      output.origin == null &&
      length(aws_lb.service) == 0 &&
      length(aws_lb_listener.https) == 0 &&
      length(aws_internet_gateway.service) == 0 &&
      length(aws_vpc_security_group_ingress_rule.https) == 0 &&
      length(aws_vpc_security_group_ingress_rule.edge_to_task) == 0 &&
      length(aws_vpc_security_group_egress_rule.task_to_https) == 0 &&
      !aws_db_instance.service.publicly_accessible
    )
    error_message = "The shadow must have no internet route, public edge or public database."
  }

  assert {
    condition = (
      aws_ecs_service.service.desired_count == 1 &&
      !aws_ecs_service.service.network_configuration[0].assign_public_ip &&
      length(aws_ecs_service.service.load_balancer) == 0 &&
      length(aws_subnet.shadow) == 2 &&
      length(aws_vpc_endpoint.shadow) == 4 &&
      length(aws_vpc_endpoint.shadow_layers) == 1
    )
    error_message = "Run one private task with image, logging and secret endpoints."
  }
}

run "reject_shadow_with_provider_secret" {
  command = plan
  variables {
    deployment_mode    = "shadow"
    name               = "synthetic-shadow"
    certificate_arn    = null
    ingress_ipv4_cidrs = []
    environment        = {}
    secret_arns = {
      BRNRD_DATABASE_URL       = "arn:aws:secretsmanager:eu-west-3:123456789012:secret:synthetic-shadow/db-AbCdEf"
      BRNRD_TELEGRAM_BOT_TOKEN = "arn:aws:secretsmanager:eu-west-3:123456789012:secret:synthetic-shadow/bot-AbCdEf"
    }
  }
  expect_failures = [aws_ecs_task_definition.service]
}

run "reject_shadow_with_production_edge" {
  command = plan
  variables {
    deployment_mode = "shadow"
    name            = "synthetic-shadow"
    environment     = {}
    secret_arns = {
      BRNRD_DATABASE_URL = "arn:aws:secretsmanager:eu-west-3:123456789012:secret:synthetic-shadow/db-AbCdEf"
    }
  }
  expect_failures = [aws_ecs_task_definition.service]
}
