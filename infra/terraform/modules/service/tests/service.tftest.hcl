mock_provider "aws" {
  source = "../../mocks/aws"
}

variables {
  name                       = "jobkb-test"
  environment                = "dev"
  vpc_id                     = "vpc-00000000000000000"
  load_balancer_subnet_ids   = ["subnet-00000000000000001", "subnet-00000000000000002"]
  task_subnet_ids            = ["subnet-00000000000000003", "subnet-00000000000000004"]
  ingress_cidr_blocks        = ["203.0.113.7/32", "198.51.100.0/24"]
  database_host              = "db.example.internal"
  database_name              = "jobkb"
  database_secret_arn        = "arn:aws:secretsmanager:us-east-1:123456789012:secret:jobkb-test/database-abc123"
  database_security_group_id = "sg-00000000000000009"
  bucket_name                = "jobkb-test-documents"
  bucket_arn                 = "arn:aws:s3:::jobkb-test-documents"
}

run "without_certificate" {
  assert {
    condition     = length(aws_lb_listener.https) == 0
    error_message = "No HTTPS listener is expected without a certificate."
  }

  assert {
    condition     = aws_lb_listener.http.default_action[0].type == "forward"
    error_message = "Without a certificate, HTTP must reach the API."
  }

  assert {
    condition     = toset(keys(aws_vpc_security_group_ingress_rule.load_balancer_http)) == toset(["198.51.100.0/24", "203.0.113.7/32"])
    error_message = "The load balancer must admit exactly the configured address ranges."
  }

  assert {
    condition     = length(aws_vpc_security_group_ingress_rule.load_balancer_https) == 0
    error_message = "Port 443 must stay closed when nothing listens on it."
  }
}

run "with_certificate" {
  variables {
    certificate_arn = "arn:aws:acm:us-east-1:123456789012:certificate/00000000-0000-0000-0000-000000000000"
  }

  assert {
    condition     = length(aws_lb_listener.https) == 1 && aws_lb_listener.https[0].default_action[0].type == "forward"
    error_message = "A certificate must produce an HTTPS listener that reaches the API."
  }

  assert {
    condition     = aws_lb_listener.http.default_action[0].type == "redirect"
    error_message = "With a certificate, HTTP must redirect to HTTPS and never reach the API."
  }

  assert {
    condition     = toset(keys(aws_vpc_security_group_ingress_rule.load_balancer_https)) == toset(["198.51.100.0/24", "203.0.113.7/32"])
    error_message = "HTTPS must be open to exactly the configured address ranges."
  }
}

run "tasks_are_only_reachable_through_the_load_balancer" {
  assert {
    condition = (
      aws_vpc_security_group_ingress_rule.tasks_from_load_balancer.referenced_security_group_id == aws_security_group.load_balancer.id
      && aws_vpc_security_group_ingress_rule.tasks_from_load_balancer.cidr_ipv4 == null
      && aws_vpc_security_group_ingress_rule.tasks_from_load_balancer.from_port == 8000
    )
    error_message = "Tasks must accept traffic from the load balancer's security group only."
  }

  assert {
    condition     = aws_vpc_security_group_egress_rule.tasks_postgres.referenced_security_group_id == "sg-00000000000000009"
    error_message = "Tasks must be allowed to reach the database's security group."
  }

  assert {
    condition     = aws_lb_target_group.api.health_check[0].path == "/readyz"
    error_message = "The load balancer must route by readiness."
  }
}

run "task_definitions" {
  variables {
    mcp_allowed_hosts = ["kb.example.com"]
    extra_environment = { JOBKB_DB_POOL_SIZE = "10" }
  }

  assert {
    condition     = jsondecode(aws_ecs_task_definition.migrate.container_definitions)[0].command == ["alembic", "upgrade", "head"]
    error_message = "The migration task must run the migrations."
  }

  # Both tasks get the same configuration.
  assert {
    condition = (
      jsondecode(aws_ecs_task_definition.api.container_definitions)[0].environment
      == jsondecode(aws_ecs_task_definition.migrate.container_definitions)[0].environment
    )
    error_message = "The API and the migration task must share their configuration."
  }

  assert {
    condition = {
      for item in jsondecode(aws_ecs_task_definition.api.container_definitions)[0].environment : item.name => item.value
      } == {
      JOBKB_BLOB_BACKEND      = "s3"
      JOBKB_DB_HOST           = "db.example.internal"
      JOBKB_DB_NAME           = "jobkb"
      JOBKB_DB_POOL_SIZE      = "10"
      JOBKB_DB_PORT           = "5432"
      JOBKB_DOCS_ENABLED      = "false"
      JOBKB_ENV               = "dev"
      JOBKB_LOG_FORMAT        = "json"
      JOBKB_LOG_LEVEL         = "INFO"
      JOBKB_MCP_ALLOWED_HOSTS = "[\"kb.example.com\"]"
      JOBKB_MCP_ENABLED       = "true"
      JOBKB_S3_BUCKET         = "jobkb-test-documents"
      JOBKB_S3_REGION         = "us-east-1"
    }
    error_message = "Unexpected container environment."
  }

  # Credentials come from Secrets Manager at start-up, never as plain values.
  assert {
    condition = {
      for item in jsondecode(aws_ecs_task_definition.api.container_definitions)[0].secrets : item.name => item.valueFrom
      } == {
      JOBKB_DB_USER     = "arn:aws:secretsmanager:us-east-1:123456789012:secret:jobkb-test/database-abc123:username::"
      JOBKB_DB_PASSWORD = "arn:aws:secretsmanager:us-east-1:123456789012:secret:jobkb-test/database-abc123:password::"
    }
    error_message = "Database credentials must be injected from the secret."
  }
}

run "autoscaling_never_goes_below_the_desired_count" {
  variables {
    desired_count = 3
    max_count     = 2
  }

  assert {
    condition     = aws_appautoscaling_target.api.min_capacity == 3 && aws_appautoscaling_target.api.max_capacity == 3
    error_message = "The autoscaling range must contain the desired count."
  }
}

run "name_is_validated" {
  command = plan

  variables {
    name = "Not A Valid Name"
  }

  expect_failures = [var.name]
}
