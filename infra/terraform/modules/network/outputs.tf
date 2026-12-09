output "vpc_id" {
  description = "ID of the VPC."
  value       = aws_vpc.this.id
}

output "public_subnet_ids" {
  description = "Subnets with a route to the internet gateway."
  value       = aws_subnet.public[*].id
}

output "private_subnet_ids" {
  description = "Subnets whose only way out is the NAT gateway (none when it is disabled)."
  value       = aws_subnet.private[*].id
}

output "database_subnet_ids" {
  description = "Subnets with no route to the internet."
  value       = aws_subnet.database[*].id
}
