terraform {
  required_version = "~> 1.12.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }
  backend "s3" {
    encrypt      = true
    use_lockfile = true
  }
}

provider "aws" {
  region = "eu-west-3"
  default_tags {
    tags = { Service = var.name }
  }
}

data "aws_availability_zones" "available" {
  state = "available"
}

locals {
  shadow  = var.deployment_mode == "shadow"
  public  = local.shadow ? {} : local.subnets
  subnets = { for index, az in slice(data.aws_availability_zones.available.names, 0, 2) : tostring(index) => az }
}

resource "aws_vpc" "service" {
  cidr_block           = "10.74.0.0/16"
  enable_dns_support   = true
  enable_dns_hostnames = true
}

resource "aws_internet_gateway" "service" {
  for_each = local.shadow ? {} : { active = true }
  vpc_id   = aws_vpc.service.id
}

resource "aws_subnet" "public" {
  for_each          = local.public
  vpc_id            = aws_vpc.service.id
  availability_zone = each.value
  cidr_block        = cidrsubnet(aws_vpc.service.cidr_block, 8, tonumber(each.key))
}

resource "aws_subnet" "database" {
  for_each          = local.subnets
  vpc_id            = aws_vpc.service.id
  availability_zone = each.value
  cidr_block        = cidrsubnet(aws_vpc.service.cidr_block, 8, 10 + tonumber(each.key))
}

resource "aws_route_table" "public" {
  for_each = local.shadow ? {} : { active = true }
  vpc_id   = aws_vpc.service.id
  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.service["active"].id
  }
}

resource "aws_route_table_association" "public" {
  for_each       = aws_subnet.public
  subnet_id      = each.value.id
  route_table_id = aws_route_table.public["active"].id
}

resource "aws_security_group" "edge" {
  for_each    = local.shadow ? {} : { active = true }
  name_prefix = "${var.name}-edge-"
  vpc_id      = aws_vpc.service.id
}

resource "aws_security_group" "task" {
  name_prefix = "${var.name}-task-"
  vpc_id      = aws_vpc.service.id
}

resource "aws_security_group" "database" {
  name_prefix = "${var.name}-database-"
  vpc_id      = aws_vpc.service.id
}

resource "aws_vpc_security_group_ingress_rule" "https" {
  for_each          = local.shadow ? toset([]) : var.ingress_ipv4_cidrs
  security_group_id = aws_security_group.edge["active"].id
  cidr_ipv4         = each.value
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}

resource "aws_vpc_security_group_egress_rule" "edge_to_task" {
  for_each                     = local.shadow ? {} : { active = true }
  security_group_id            = aws_security_group.edge["active"].id
  referenced_security_group_id = aws_security_group.task.id
  ip_protocol                  = "tcp"
  from_port                    = 8000
  to_port                      = 8000
}

resource "aws_vpc_security_group_ingress_rule" "edge_to_task" {
  for_each                     = local.shadow ? {} : { active = true }
  security_group_id            = aws_security_group.task.id
  referenced_security_group_id = aws_security_group.edge["active"].id
  ip_protocol                  = "tcp"
  from_port                    = 8000
  to_port                      = 8000
}

resource "aws_vpc_security_group_egress_rule" "task_to_https" {
  for_each          = local.shadow ? {} : { active = true }
  security_group_id = aws_security_group.task.id
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}

resource "aws_vpc_security_group_egress_rule" "task_to_database" {
  security_group_id            = aws_security_group.task.id
  referenced_security_group_id = aws_security_group.database.id
  ip_protocol                  = "tcp"
  from_port                    = 5432
  to_port                      = 5432
}

resource "aws_vpc_security_group_ingress_rule" "task_to_database" {
  security_group_id            = aws_security_group.database.id
  referenced_security_group_id = aws_security_group.task.id
  ip_protocol                  = "tcp"
  from_port                    = 5432
  to_port                      = 5432
}

resource "aws_db_subnet_group" "service" {
  name       = var.name
  subnet_ids = values(aws_subnet.database)[*].id
}

resource "aws_db_parameter_group" "service" {
  name   = "${var.name}-pg${var.postgres_version}"
  family = "postgres${var.postgres_version}"
  parameter {
    name  = "rds.force_ssl"
    value = "1"
  }
  lifecycle {
    create_before_destroy = true
  }
}

resource "aws_db_instance" "service" {
  identifier                  = var.name
  engine                      = "postgres"
  engine_version              = var.postgres_version
  instance_class              = var.database_instance_class
  allocated_storage           = var.database_storage_gib
  storage_type                = "gp3"
  storage_encrypted           = true
  db_name                     = "brnrd"
  username                    = "brnrd_admin"
  manage_master_user_password = true
  db_subnet_group_name        = aws_db_subnet_group.service.name
  parameter_group_name        = aws_db_parameter_group.service.name
  vpc_security_group_ids      = [aws_security_group.database.id]
  publicly_accessible         = false
  backup_retention_period     = 7
  copy_tags_to_snapshot       = true
  deletion_protection         = true
  skip_final_snapshot         = false
  final_snapshot_identifier   = "${var.name}-final"

  lifecycle {
    prevent_destroy = true
  }
}

resource "aws_ecr_repository" "service" {
  name                 = var.name
  image_tag_mutability = "IMMUTABLE"
  image_scanning_configuration {
    scan_on_push = true
  }
}

resource "aws_lb" "service" {
  for_each                   = local.shadow ? {} : { active = true }
  name                       = var.name
  internal                   = false
  load_balancer_type         = "application"
  security_groups            = [aws_security_group.edge["active"].id]
  subnets                    = values(aws_subnet.public)[*].id
  idle_timeout               = 60
  drop_invalid_header_fields = true
  enable_deletion_protection = true
  depends_on                 = [aws_route_table_association.public]
}

resource "aws_lb_target_group" "service" {
  for_each             = local.shadow ? {} : { active = true }
  name                 = var.name
  port                 = 8000
  protocol             = "HTTP"
  target_type          = "ip"
  vpc_id               = aws_vpc.service.id
  deregistration_delay = 45
  health_check {
    path = "/healthz"
  }
}

resource "aws_lb_listener" "https" {
  for_each          = local.shadow ? {} : { active = true }
  load_balancer_arn = aws_lb.service["active"].arn
  port              = 443
  protocol          = "HTTPS"
  certificate_arn   = var.certificate_arn
  ssl_policy        = "ELBSecurityPolicy-TLS13-1-2-2021-06"
  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.service["active"].arn
  }
}

moved {
  from = aws_internet_gateway.service
  to   = aws_internet_gateway.service["active"]
}

moved {
  from = aws_route_table.public
  to   = aws_route_table.public["active"]
}

moved {
  from = aws_security_group.edge
  to   = aws_security_group.edge["active"]
}

moved {
  from = aws_vpc_security_group_egress_rule.edge_to_task
  to   = aws_vpc_security_group_egress_rule.edge_to_task["active"]
}

moved {
  from = aws_vpc_security_group_ingress_rule.edge_to_task
  to   = aws_vpc_security_group_ingress_rule.edge_to_task["active"]
}

moved {
  from = aws_vpc_security_group_egress_rule.task_to_https
  to   = aws_vpc_security_group_egress_rule.task_to_https["active"]
}

moved {
  from = aws_lb.service
  to   = aws_lb.service["active"]
}

moved {
  from = aws_lb_target_group.service
  to   = aws_lb_target_group.service["active"]
}

moved {
  from = aws_lb_listener.https
  to   = aws_lb_listener.https["active"]
}
