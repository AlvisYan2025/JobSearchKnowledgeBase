variable "name" {
  description = "Prefix for resource names, e.g. \"jobkb-dev\"."
  type        = string
}

variable "github_repository" {
  description = "Repository allowed to deploy, as \"owner/name\"."
  type        = string

  validation {
    condition     = can(regex("^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", var.github_repository))
    error_message = "github_repository must look like \"owner/name\"."
  }
}

variable "github_environment" {
  description = "GitHub environment whose jobs may assume the role, e.g. \"dev\"."
  type        = string
}

variable "oidc_provider_arn" {
  description = "ARN of the account's existing GitHub OIDC provider. When null, one is created."
  type        = string
  default     = null
}

variable "ecr_repository_arn" {
  description = "Registry the workflow pushes images to."
  type        = string
}

variable "cluster_name" {
  description = "Name of the ECS cluster."
  type        = string
}

variable "cluster_arn" {
  description = "ARN of the ECS cluster."
  type        = string
}

variable "service_arn" {
  description = "ARN of the ECS service the workflow updates."
  type        = string
}

variable "migrate_task_family" {
  description = "Task definition family the workflow runs before each deployment."
  type        = string
}

variable "execution_role_arn" {
  description = "Execution role used by the task definitions."
  type        = string
}

variable "task_role_arn" {
  description = "Task role used by the task definitions."
  type        = string
}
