variable "aws_region" {
  description = "AWS region to deploy to."
  type        = string
  default     = "us-east-1"
}

variable "vpc_cidr" {
  description = "Address range of the VPC."
  type        = string
  default     = "10.20.0.0/16"
}

variable "certificate_arn" {
  description = "ACM certificate for the API's domain name, in the same region. Required: production is HTTPS only."
  type        = string

  validation {
    condition     = can(regex("^arn:aws[a-z-]*:acm:", var.certificate_arn))
    error_message = "certificate_arn must be the ARN of an ACM certificate."
  }
}

variable "ingress_cidr_blocks" {
  description = "IPv4 ranges allowed to reach the API. The default admits anyone, since every request needs an API key; narrow it if your agents call from known addresses."
  type        = list(string)
  default     = ["0.0.0.0/0"]

  validation {
    condition     = length(var.ingress_cidr_blocks) > 0 && alltrue([for cidr in var.ingress_cidr_blocks : can(cidrhost(cidr, 0))])
    error_message = "ingress_cidr_blocks must be a non-empty list of valid IPv4 CIDR blocks."
  }
}

variable "mcp_allowed_hosts" {
  description = "Host names accepted by the MCP endpoint, normally the API's domain name. Empty disables the check."
  type        = list(string)
  default     = []
}

variable "database_instance_class" {
  description = "RDS instance class."
  type        = string
  default     = "db.t4g.small"
}

variable "database_multi_az" {
  description = "Keep a standby database in a second availability zone. Roughly doubles the database cost; for a single user's knowledge base, backups alone may be enough."
  type        = bool
  default     = true
}

variable "database_password_version" {
  description = "Raise by one to rotate the database password, then restart the API tasks (see the README)."
  type        = number
  default     = 1
}

variable "task_cpu" {
  description = "Fargate CPU units per API task (256 = 0.25 vCPU)."
  type        = number
  default     = 512
}

variable "task_memory" {
  description = "Fargate memory in MiB per API task."
  type        = number
  default     = 1024
}

variable "desired_count" {
  description = "Number of API tasks, spread over availability zones. Two keeps the API up while one is replaced or its zone fails."
  type        = number
  default     = 2
}

variable "max_count" {
  description = "Upper bound for autoscaling."
  type        = number
  default     = 4
}

variable "github_repository" {
  description = "Repository allowed to deploy here, as \"owner/name\". Null creates no deploy role."
  type        = string
  default     = null
}

variable "github_oidc_provider_arn" {
  description = "ARN of the account's existing GitHub OIDC provider. Null creates one."
  type        = string
  default     = null
}
