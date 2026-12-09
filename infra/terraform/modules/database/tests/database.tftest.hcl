mock_provider "aws" {
  source = "../../mocks/aws"
}

mock_provider "random" {}

variables {
  name                       = "jobkb-test"
  vpc_id                     = "vpc-00000000000000000"
  subnet_ids                 = ["subnet-00000000000000001", "subnet-00000000000000002"]
  ingress_security_group_ids = { api = "sg-00000000000000001" }
}

run "defaults" {
  assert {
    condition     = aws_db_instance.this.publicly_accessible == false
    error_message = "The database must never be publicly accessible."
  }

  assert {
    condition     = aws_db_instance.this.storage_encrypted
    error_message = "The database must be encrypted at rest."
  }

  assert {
    condition     = aws_db_instance.this.deletion_protection && !aws_db_instance.this.skip_final_snapshot
    error_message = "By default the database must be protected against deletion."
  }

  # The password travels through write-only arguments, which are never stored.
  assert {
    condition     = aws_db_instance.this.password == null && aws_secretsmanager_secret_version.master.secret_string == null
    error_message = "The master password must not be stored in the Terraform state."
  }

  assert {
    condition     = aws_db_instance.this.password_wo_version == 1 && aws_secretsmanager_secret_version.master.secret_string_wo_version == 1
    error_message = "The secret and the database must be on the same password version."
  }

  assert {
    condition     = toset(keys(aws_vpc_security_group_ingress_rule.postgres)) == toset(["api"])
    error_message = "Only the named security groups may reach the database."
  }

  assert {
    condition = alltrue([
      for rule in aws_vpc_security_group_ingress_rule.postgres :
      rule.cidr_ipv4 == null && rule.cidr_ipv6 == null && rule.from_port == 5432 && rule.to_port == 5432
    ])
    error_message = "Database access must be granted to security groups on port 5432, never to address ranges."
  }

  assert {
    condition = contains(
      [for parameter in aws_db_parameter_group.this.parameter : "${parameter.name}=${parameter.value}"],
      "rds.force_ssl=1",
    )
    error_message = "The database must refuse unencrypted connections."
  }
}

run "password_rotation" {
  variables {
    password_version = 2
  }

  assert {
    condition     = aws_db_instance.this.password_wo_version == 2 && aws_secretsmanager_secret_version.master.secret_string_wo_version == 2
    error_message = "Raising password_version must reach both the secret and the database."
  }
}

run "needs_two_subnets" {
  command = plan

  variables {
    subnet_ids = ["subnet-00000000000000001"]
  }

  expect_failures = [var.subnet_ids]
}
