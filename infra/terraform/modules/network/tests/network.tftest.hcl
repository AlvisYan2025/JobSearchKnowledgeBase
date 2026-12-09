mock_provider "aws" {
  source = "../../mocks/aws"
}

variables {
  name     = "jobkb-test"
  vpc_cidr = "10.0.0.0/16"
}

run "with_nat_gateway" {
  assert {
    condition     = length(aws_subnet.public) == 2 && length(aws_subnet.private) == 2 && length(aws_subnet.database) == 2
    error_message = "Expected every tier in two availability zones."
  }

  assert {
    condition = length(distinct(concat(
      aws_subnet.public[*].cidr_block,
      aws_subnet.private[*].cidr_block,
      aws_subnet.database[*].cidr_block,
    ))) == 6
    error_message = "Subnet address ranges must not repeat."
  }

  assert {
    condition     = aws_subnet.public[0].availability_zone != aws_subnet.public[1].availability_zone
    error_message = "Subnets of a tier must be in different availability zones."
  }

  assert {
    condition     = length(aws_nat_gateway.this) == 1 && length(aws_route.private_nat) == 1
    error_message = "Private subnets need a route through the NAT gateway."
  }

  assert {
    condition     = alltrue([for subnet in aws_subnet.public : subnet.map_public_ip_on_launch != true])
    error_message = "Nothing should get a public address just by being in a public subnet."
  }

  # The default security group loses its rules, so nothing can rely on it.
  assert {
    condition     = length(aws_default_security_group.this.ingress) == 0 && length(aws_default_security_group.this.egress) == 0
    error_message = "The default security group must have no rules."
  }
}

run "without_nat_gateway" {
  variables {
    enable_nat_gateway = false
  }

  assert {
    condition     = length(aws_nat_gateway.this) == 0 && length(aws_eip.nat) == 0 && length(aws_route.private_nat) == 0
    error_message = "Nothing NAT-related may be created when the NAT gateway is off."
  }
}
