variable "name" {
  description = "Identifier of the database instance and prefix for related resources, e.g. \"jobkb-dev\"."
  type        = string
}

variable "vpc_id" {
  description = "VPC the database lives in."
  type        = string
}

variable "subnet_ids" {
  description = "Subnets for the database, in at least two availability zones. Use subnets without a route to the internet."
  type        = list(string)

  validation {
    condition     = length(var.subnet_ids) >= 2
    error_message = "RDS needs subnets in at least two availability zones."
  }
}

variable "ingress_security_group_ids" {
  description = "Security groups allowed to connect, keyed by a short label used in the rule description, e.g. { api = \"sg-...\" }."
  type        = map(string)
}

variable "engine_major_version" {
  description = "PostgreSQL major version. Minor versions are applied automatically."
  type        = string
  default     = "17"
}

variable "instance_class" {
  description = "RDS instance class."
  type        = string
  default     = "db.t4g.micro"
}

variable "allocated_storage_gb" {
  description = "Initial storage in GiB."
  type        = number
  default     = 20
}

variable "max_allocated_storage_gb" {
  description = "Upper limit for storage autoscaling in GiB."
  type        = number
  default     = 100
}

variable "database_name" {
  description = "Name of the database created inside the instance."
  type        = string
  default     = "jobkb"
}

variable "username" {
  description = "Master user name."
  type        = string
  default     = "jobkb"
}

variable "password_version" {
  description = "Raise by one to generate and set a new master password. Running tasks keep the old one, so redeploy the service right after."
  type        = number
  default     = 1
}

variable "secret_recovery_window_days" {
  description = "Days a deleted credentials secret can still be restored. 0 deletes immediately."
  type        = number
  default     = 7
}

variable "multi_az" {
  description = "Keep a standby replica in a second availability zone for automatic failover. Roughly doubles the cost."
  type        = bool
  default     = false
}

variable "backup_retention_days" {
  description = "Days automated backups are kept (point-in-time recovery window)."
  type        = number
  default     = 7
}

variable "deletion_protection" {
  description = "Refuse to delete the instance until this is switched off."
  type        = bool
  default     = true
}

variable "skip_final_snapshot" {
  description = "Skip the snapshot normally taken when the instance is deleted. Only for throwaway environments."
  type        = bool
  default     = false
}

variable "performance_insights_enabled" {
  description = "Enable Performance Insights (7 days of history are free)."
  type        = bool
  default     = true
}

variable "slow_query_log_threshold_ms" {
  description = "Log statements slower than this many milliseconds. -1 disables the log."
  type        = number
  default     = 1000
}

variable "apply_immediately" {
  description = "Apply changes that need a restart right away instead of in the next maintenance window."
  type        = bool
  default     = false
}
