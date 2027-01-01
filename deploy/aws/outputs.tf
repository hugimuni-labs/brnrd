output "registry" {
  value = aws_ecr_repository.service.repository_url
}

output "origin" {
  value = try(aws_lb.service["active"].dns_name, null)
}

output "database_endpoint" {
  value = aws_db_instance.service.address
}

output "database_security_group_id" {
  value = aws_security_group.database.id
}

output "vpc_id" {
  value = aws_vpc.service.id
}

output "deployment_mode" {
  value = var.deployment_mode
}
