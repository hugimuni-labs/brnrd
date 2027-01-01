resource "aws_subnet" "shadow" {
  for_each          = local.shadow ? local.subnets : {}
  vpc_id            = aws_vpc.service.id
  availability_zone = each.value
  cidr_block        = cidrsubnet(aws_vpc.service.cidr_block, 8, 20 + tonumber(each.key))
}

resource "aws_route_table" "shadow" {
  count  = local.shadow ? 1 : 0
  vpc_id = aws_vpc.service.id
}

resource "aws_route_table_association" "shadow" {
  for_each       = aws_subnet.shadow
  subnet_id      = each.value.id
  route_table_id = aws_route_table.shadow[0].id
}

resource "aws_security_group" "shadow_endpoints" {
  count       = local.shadow ? 1 : 0
  name_prefix = "${var.name}-endpoints-"
  vpc_id      = aws_vpc.service.id
}

resource "aws_vpc_security_group_ingress_rule" "shadow_endpoints" {
  count                        = local.shadow ? 1 : 0
  security_group_id            = aws_security_group.shadow_endpoints[0].id
  referenced_security_group_id = aws_security_group.task.id
  ip_protocol                  = "tcp"
  from_port                    = 443
  to_port                      = 443
}

resource "aws_vpc_security_group_egress_rule" "shadow_endpoints" {
  count                        = local.shadow ? 1 : 0
  security_group_id            = aws_security_group.task.id
  referenced_security_group_id = aws_security_group.shadow_endpoints[0].id
  ip_protocol                  = "tcp"
  from_port                    = 443
  to_port                      = 443
}

resource "aws_vpc_endpoint" "shadow" {
  for_each            = local.shadow ? toset(["ecr.api", "ecr.dkr", "logs", "secretsmanager"]) : toset([])
  vpc_id              = aws_vpc.service.id
  service_name        = "com.amazonaws.eu-west-3.${each.key}"
  vpc_endpoint_type   = "Interface"
  private_dns_enabled = true
  subnet_ids          = values(aws_subnet.shadow)[*].id
  security_group_ids  = [aws_security_group.shadow_endpoints[0].id]
}

resource "aws_vpc_endpoint" "shadow_layers" {
  count             = local.shadow ? 1 : 0
  vpc_id            = aws_vpc.service.id
  service_name      = "com.amazonaws.eu-west-3.s3"
  vpc_endpoint_type = "Gateway"
  route_table_ids   = [aws_route_table.shadow[0].id]
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = "*"
      Action    = "s3:GetObject"
      Resource  = "arn:aws:s3:::prod-eu-west-3-starport-layer-bucket/*"
    }]
  })
}

resource "aws_vpc_security_group_egress_rule" "shadow_layers" {
  count             = local.shadow ? 1 : 0
  security_group_id = aws_security_group.task.id
  prefix_list_id    = aws_vpc_endpoint.shadow_layers[0].prefix_list_id
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}
