variable "name" {
  description = "Prefix for resource names, e.g. \"jobkb-dev\". At most 24 characters."
  type        = string

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,23}$", var.name))
    error_message = "name must be 2-24 characters: lower-case letters, digits and hyphens, starting with a letter."
  }
}

variable "environment" {
  description = "Value of JOBKB_ENV: \"dev\" or \"prod\"."
  type        = string

  validation {
    condition     = contains(["dev", "prod"], var.environment)
    error_message = "environment must be \"dev\" or \"prod\"."
  }
}

# --- Network --------------------------------------------------------------------

variable "vpc_id" {
  description = "VPC to run in."
  type        = string
}

variable "load_balancer_subnet_ids" {
  description = "Public subnets for the load balancer, in at least two availability zones."
  type        = list(string)
}

variable "task_subnet_ids" {
  description = "Subnets the tasks run in. Private subnets behind a NAT gateway, or public subnets together with assign_public_ip."
  type        = list(string)
}

variable "assign_public_ip" {
  description = "Give tasks a public IP address. Required when they run in public subnets, so they can reach AWS services; the security group still only admits the load balancer."
  type        = bool
  default     = false
}

variable "ingress_cidr_blocks" {
  description = "IPv4 ranges allowed to reach the load balancer, e.g. [\"203.0.113.7/32\"] for one address or [\"0.0.0.0/0\"] for anyone."
  type        = list(string)

  validation {
    condition     = length(var.ingress_cidr_blocks) > 0 && alltrue([for cidr in var.ingress_cidr_blocks : can(cidrhost(cidr, 0))])
    error_message = "ingress_cidr_blocks must be a non-empty list of valid IPv4 CIDR blocks."
  }
}

variable "certificate_arn" {
  description = "ACM certificate for HTTPS. When null the API is served over plain HTTP, which exposes API keys on the network: only for short tests."
  type        = string
  default     = null
}

variable "load_balancer_deletion_protection" {
  description = "Refuse to delete the load balancer until this is switched off."
  type        = bool
  default     = false
}

# --- Application ----------------------------------------------------------------

variable "image_tag" {
  description = "Image tag the task definitions are first created with. Later deployments are made by the deploy workflow and are not tracked here."
  type        = string
  default     = "initial"
}

variable "cpu" {
  description = "Fargate CPU units for the API task (256 = 0.25 vCPU)."
  type        = number
  default     = 256
}

variable "memory" {
  description = "Fargate memory in MiB for the API task."
  type        = number
  default     = 512
}

variable "cpu_architecture" {
  description = "\"X86_64\" or \"ARM64\". Must match the architecture the image is built for."
  type        = string
  default     = "X86_64"

  validation {
    condition     = contains(["X86_64", "ARM64"], var.cpu_architecture)
    error_message = "cpu_architecture must be \"X86_64\" or \"ARM64\"."
  }
}

variable "desired_count" {
  description = "Number of API tasks to run, and the lower bound for autoscaling."
  type        = number
  default     = 1
}

variable "max_count" {
  description = "Upper bound for autoscaling."
  type        = number
  default     = 2
}

variable "log_level" {
  description = "Application log level."
  type        = string
  default     = "INFO"
}

variable "log_retention_days" {
  description = "Days application logs are kept in CloudWatch."
  type        = number
  default     = 30
}

variable "docs_enabled" {
  description = "Serve the interactive API documentation at /docs."
  type        = bool
  default     = false
}

variable "mcp_enabled" {
  description = "Serve the MCP endpoint for agents at /mcp."
  type        = bool
  default     = true
}

variable "mcp_allowed_hosts" {
  description = "Host names accepted by the MCP endpoint, e.g. [\"kb.example.com\"]. Empty disables the check."
  type        = list(string)
  default     = []
}

variable "extra_environment" {
  description = "Additional environment variables for the container. Never put secrets here."
  type        = map(string)
  default     = {}
}

variable "container_insights" {
  description = "Collect per-task metrics with CloudWatch Container Insights (adds cost)."
  type        = bool
  default     = false
}

variable "image_retention_count" {
  description = "Number of images kept in the registry."
  type        = number
  default     = 20
}

variable "force_delete_images" {
  description = "Allow Terraform to delete the registry even when it still holds images."
  type        = bool
  default     = false
}

# --- Dependencies ---------------------------------------------------------------

variable "database_host" {
  description = "Host name of the database."
  type        = string
}

variable "database_port" {
  description = "Port of the database."
  type        = number
  default     = 5432
}

variable "database_name" {
  description = "Name of the database."
  type        = string
}

variable "database_secret_arn" {
  description = "Secrets Manager secret with the JSON keys \"username\" and \"password\"."
  type        = string
}

variable "database_security_group_id" {
  description = "Security group of the database, for the tasks' outbound rule."
  type        = string
}

variable "bucket_name" {
  description = "Name of the documents bucket."
  type        = string
}

variable "bucket_arn" {
  description = "ARN of the documents bucket."
  type        = string
}
