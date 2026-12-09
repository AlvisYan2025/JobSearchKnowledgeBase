# Builds the whole environment against mocked providers: no AWS account,
# credentials or network calls are involved. Run with `terraform test`.

mock_provider "aws" {
  source = "../../mocks/aws"
}

mock_provider "random" {}

variables {
  certificate_arn = "arn:aws:acm:us-east-1:123456789012:certificate/00000000-0000-0000-0000-000000000000"
}

run "defaults" {
  assert {
    condition     = output.documents_bucket == "jobkb-prod-documents-123456789012"
    error_message = "Unexpected bucket name."
  }

  assert {
    condition     = startswith(output.url, "https://")
    error_message = "Production must be served over HTTPS."
  }

  # Tasks sit in the private subnets and reach the internet through the NAT gateway.
  assert {
    condition     = output.github_environment_variables.TASK_ASSIGN_PUBLIC_IP == "DISABLED"
    error_message = "Production tasks must not have public addresses."
  }

  assert {
    condition     = sort(split(",", output.github_environment_variables.TASK_SUBNET_IDS)) == sort(module.network.private_subnet_ids)
    error_message = "Tasks are expected in the private subnets."
  }
}

run "certificate_is_required" {
  command = plan

  variables {
    certificate_arn = "not-an-arn"
  }

  expect_failures = [var.certificate_arn]
}

run "ingress_must_be_valid" {
  command = plan

  variables {
    ingress_cidr_blocks = ["not-a-cidr"]
  }

  expect_failures = [var.ingress_cidr_blocks]
}
