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
