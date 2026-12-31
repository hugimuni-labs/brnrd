output "registry" {
  value = aws_ecr_repository.service.repository_url
}

output "origin" {
  value = aws_lb.service.dns_name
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
