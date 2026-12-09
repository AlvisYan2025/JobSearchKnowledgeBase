# Development environment: the same building blocks as production, sized and
# configured to cost as little as possible. See ../../README.md before applying.

provider "aws" {
  region = var.aws_region

  default_tags {
    tags = {
      Project     = "jobkb"
      Environment = local.environment
      ManagedBy   = "terraform"
    }
  }
}

data "aws_caller_identity" "current" {}

locals {
  environment = "dev"
  name        = "jobkb-${local.environment}"
}

module "network" {
  source = "../../modules/network"

  name     = local.name
  vpc_cidr = var.vpc_cidr

  # No NAT gateway: tasks run in the public subnets with a public address, and are
  # still only reachable through the load balancer. Saves about 32 USD per month.
  enable_nat_gateway = false
}

module "storage" {
  source = "../../modules/storage"

  # Bucket names are global; the account ID keeps this one unique.
  bucket_name   = "${local.name}-documents-${data.aws_caller_identity.current.account_id}"
  force_destroy = true

  noncurrent_version_expiration_days = 14
}

module "database" {
  source = "../../modules/database"

  name       = local.name
  vpc_id     = module.network.vpc_id
  subnet_ids = module.network.database_subnet_ids

  ingress_security_group_ids = { api = module.service.task_security_group_id }

  instance_class   = var.database_instance_class
  password_version = var.database_password_version

  # A throwaway environment: no standby, short backups, and deletable.
  multi_az                    = false
  backup_retention_days       = 1
  deletion_protection         = false
  skip_final_snapshot         = true
  secret_recovery_window_days = 0
  apply_immediately           = true
}

module "service" {
  source = "../../modules/service"

  name        = local.name
  environment = local.environment

  vpc_id                   = module.network.vpc_id
  load_balancer_subnet_ids = module.network.public_subnet_ids
  task_subnet_ids          = module.network.public_subnet_ids
  assign_public_ip         = true
  ingress_cidr_blocks      = var.ingress_cidr_blocks
  certificate_arn          = var.certificate_arn

  cpu           = 256
  memory        = 512
  desired_count = 1
  max_count     = 1

  docs_enabled        = true
  log_retention_days  = 14
  force_delete_images = true
  mcp_allowed_hosts   = var.mcp_allowed_hosts

  database_host              = module.database.host
  database_port              = module.database.port
  database_name              = module.database.database_name
  database_secret_arn        = module.database.secret_arn
  database_security_group_id = module.database.security_group_id

  bucket_name = module.storage.bucket_name
  bucket_arn  = module.storage.bucket_arn
}

module "github_deploy_role" {
  source = "../../modules/github_deploy_role"
  count  = var.github_repository != null ? 1 : 0

  name               = local.name
  github_repository  = var.github_repository
  github_environment = local.environment
  oidc_provider_arn  = var.github_oidc_provider_arn

  ecr_repository_arn  = module.service.ecr_repository_arn
  cluster_name        = module.service.cluster_name
  cluster_arn         = module.service.cluster_arn
  service_arn         = module.service.service_arn
  migrate_task_family = module.service.migrate_task_family
  execution_role_arn  = module.service.execution_role_arn
  task_role_arn       = module.service.task_role_arn
}
