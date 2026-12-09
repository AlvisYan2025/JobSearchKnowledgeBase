# Production environment. HTTPS is mandatory, tasks run in private subnets, and the
# database is protected against accidental deletion. See ../../README.md.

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
  environment = "prod"
  name        = "jobkb-${local.environment}"
}

module "network" {
  source = "../../modules/network"

  name               = local.name
  vpc_cidr           = var.vpc_cidr
  enable_nat_gateway = true
}

module "storage" {
  source = "../../modules/storage"

  # Bucket names are global; the account ID keeps this one unique.
  bucket_name   = "${local.name}-documents-${data.aws_caller_identity.current.account_id}"
  force_destroy = false

  noncurrent_version_expiration_days = 90
}

module "database" {
  source = "../../modules/database"

  name       = local.name
  vpc_id     = module.network.vpc_id
  subnet_ids = module.network.database_subnet_ids

  ingress_security_group_ids = { api = module.service.task_security_group_id }

  instance_class   = var.database_instance_class
  multi_az         = var.database_multi_az
  password_version = var.database_password_version

  backup_retention_days       = 14
  deletion_protection         = true
  skip_final_snapshot         = false
  secret_recovery_window_days = 30
}

module "service" {
  source = "../../modules/service"

  name        = local.name
  environment = local.environment

  vpc_id                   = module.network.vpc_id
  load_balancer_subnet_ids = module.network.public_subnet_ids
  task_subnet_ids          = module.network.private_subnet_ids
  assign_public_ip         = false
  ingress_cidr_blocks      = var.ingress_cidr_blocks
  certificate_arn          = var.certificate_arn

  load_balancer_deletion_protection = true

  cpu           = var.task_cpu
  memory        = var.task_memory
  desired_count = var.desired_count
  max_count     = var.max_count

  docs_enabled       = false
  log_retention_days = 90
  container_insights = true
  mcp_allowed_hosts  = var.mcp_allowed_hosts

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
