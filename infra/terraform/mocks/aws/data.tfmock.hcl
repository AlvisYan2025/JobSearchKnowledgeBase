# Stand-ins for what the tests would otherwise ask AWS. With these, `terraform test`
# needs no AWS account, credentials or network access.

mock_data "aws_caller_identity" {
  defaults = {
    account_id = "123456789012"
  }
}

mock_data "aws_region" {
  defaults = {
    region = "us-east-1"
  }
}

mock_data "aws_availability_zones" {
  defaults = {
    names = ["us-east-1a", "us-east-1b", "us-east-1c"]
  }
}

mock_data "aws_iam_policy_document" {
  defaults = {
    json = "{\"Version\":\"2012-10-17\",\"Statement\":[]}"
  }
}

# What the database module reads back from Secrets Manager. Not a real credential.
mock_ephemeral "aws_secretsmanager_secret_version" {
  defaults = {
    secret_string = "{\"username\":\"jobkb\",\"password\":\"mock-password\"}"
  }
}

# Mocked resources get random strings for the values AWS would compute. That is
# fine except for ARNs, which other resources check the shape of.
mock_resource "aws_iam_role" {
  defaults = {
    arn = "arn:aws:iam::123456789012:role/mock"
  }
}

mock_resource "aws_lb" {
  defaults = {
    arn      = "arn:aws:elasticloadbalancing:us-east-1:123456789012:loadbalancer/app/mock/0123456789abcdef"
    dns_name = "mock-123456789.us-east-1.elb.amazonaws.com"
  }
}

mock_resource "aws_lb_target_group" {
  defaults = {
    arn = "arn:aws:elasticloadbalancing:us-east-1:123456789012:targetgroup/mock/0123456789abcdef"
  }
}
