variable "aws_region" {
  description = "AWS region to deploy to."
  type        = string
  default     = "us-east-1"
}

variable "vpc_cidr" {
  description = "Address range of the VPC."
  type        = string
  default     = "10.10.0.0/16"
}

variable "ingress_cidr_blocks" {
  description = "IPv4 ranges allowed to reach the API. No default on purpose: for a development stack, prefer your own address, e.g. [\"203.0.113.7/32\"]."
  type        = list(string)

  validation {
    condition     = length(var.ingress_cidr_blocks) > 0 && alltrue([for cidr in var.ingress_cidr_blocks : can(cidrhost(cidr, 0))])
    error_message = "ingress_cidr_blocks must be a non-empty list of valid IPv4 CIDR blocks."
  }
}

variable "certificate_arn" {
  description = "ACM certificate for HTTPS. Without one the API is served over plain HTTP: keep ingress_cidr_blocks narrow and do not store real data."
  type        = string
  default     = null
}

variable "mcp_allowed_hosts" {
  description = "Host names accepted by the MCP endpoint. Empty disables the check."
  type        = list(string)
  default     = []
}

variable "database_instance_class" {
  description = "RDS instance class."
  type        = string
  default     = "db.t4g.micro"
}

variable "database_password_version" {
  description = "Raise by one to rotate the database password, then restart the API tasks (see the README)."
  type        = number
  default     = 1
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
