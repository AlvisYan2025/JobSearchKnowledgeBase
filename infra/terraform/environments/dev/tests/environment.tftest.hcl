# Builds the whole environment against mocked providers: no AWS account,
# credentials or network calls are involved. Run with `terraform test`.

mock_provider "aws" {
  source = "../../mocks/aws"
}

mock_provider "random" {}

variables {
  ingress_cidr_blocks = ["203.0.113.7/32"]
}

run "defaults" {
  assert {
    condition     = output.documents_bucket == "jobkb-dev-documents-123456789012"
    error_message = "Unexpected bucket name."
  }

  assert {
    condition     = startswith(output.url, "http://")
    error_message = "Without a certificate the API is expected on plain HTTP."
  }

  # No NAT gateway here, so tasks sit in the public subnets with a public address.
  assert {
    condition     = output.github_environment_variables.TASK_ASSIGN_PUBLIC_IP == "ENABLED"
    error_message = "Tasks need a public address when there is no NAT gateway."
  }

  assert {
    condition     = sort(split(",", output.github_environment_variables.TASK_SUBNET_IDS)) == sort(module.network.public_subnet_ids)
    error_message = "Tasks are expected in the public subnets."
  }

  assert {
    condition     = output.github_environment_variables.AWS_DEPLOY_ROLE_ARN == null
    error_message = "No deploy role is expected unless a repository is named."
  }
}

run "with_certificate_and_deploy_role" {
  variables {
    certificate_arn   = "arn:aws:acm:us-east-1:123456789012:certificate/00000000-0000-0000-0000-000000000000"
    github_repository = "example/jobkb"
  }

  assert {
    condition     = startswith(output.url, "https://")
    error_message = "With a certificate the API is expected on HTTPS."
  }

  assert {
    condition     = output.github_environment_variables.AWS_DEPLOY_ROLE_ARN != null
    error_message = "Naming a repository must create the deploy role."
  }
}

run "ingress_must_be_given" {
  command = plan

  variables {
    ingress_cidr_blocks = []
  }

  expect_failures = [var.ingress_cidr_blocks]
}

run "ingress_must_be_valid" {
  command = plan

  variables {
    ingress_cidr_blocks = ["not-a-cidr"]
  }

  expect_failures = [var.ingress_cidr_blocks]
}
