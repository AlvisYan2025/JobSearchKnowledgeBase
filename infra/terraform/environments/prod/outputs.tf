output "url" {
  description = "Address of the API."
  value       = module.service.url
}

output "load_balancer_dns_name" {
  description = "Target for a DNS record pointing your own domain at the API."
  value       = module.service.load_balancer_dns_name
}

output "ecr_repository_url" {
  description = "Address images are pushed to."
  value       = module.service.ecr_repository_url
}

output "documents_bucket" {
  description = "Bucket holding the uploaded documents."
  value       = module.storage.bucket_name
}

output "database_secret_arn" {
  description = "Secret holding the database credentials."
  value       = module.database.secret_arn
}

output "log_group_name" {
  description = "CloudWatch log group of the application."
  value       = module.service.log_group_name
}

output "github_oidc_provider_arn" {
  description = "Pass as github_oidc_provider_arn to other environments in this account."
  value       = one(module.github_deploy_role[*].oidc_provider_arn)
}

# Everything the deploy workflow needs. Copy these into the variables of the
# GitHub environment with the same name as this one. None of them is a secret.
output "github_environment_variables" {
  description = "Variables to set on the GitHub environment used by the deploy workflow."
  value = {
    AWS_REGION             = var.aws_region
    AWS_DEPLOY_ROLE_ARN    = one(module.github_deploy_role[*].role_arn)
    ECR_REPOSITORY         = module.service.ecr_repository_name
    ECS_CLUSTER            = module.service.cluster_name
    ECS_SERVICE            = module.service.service_name
    API_TASK_FAMILY        = module.service.api_task_family
    API_CONTAINER_NAME     = module.service.container_name
    MIGRATE_TASK_FAMILY    = module.service.migrate_task_family
    TASK_SUBNET_IDS        = join(",", module.service.task_subnet_ids)
    TASK_SECURITY_GROUP_ID = module.service.task_security_group_id
    TASK_ASSIGN_PUBLIC_IP  = module.service.assign_public_ip ? "ENABLED" : "DISABLED"
  }
}
