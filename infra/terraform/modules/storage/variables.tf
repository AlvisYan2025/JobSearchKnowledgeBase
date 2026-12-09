variable "bucket_name" {
  description = "Globally unique name of the bucket."
  type        = string
}

variable "force_destroy" {
  description = "Allow Terraform to delete the bucket even when it still holds files. Leave false anywhere the documents matter."
  type        = bool
  default     = false
}

variable "noncurrent_version_expiration_days" {
  description = "How long a deleted or replaced file remains recoverable."
  type        = number
  default     = 90

  validation {
    condition     = var.noncurrent_version_expiration_days >= 1
    error_message = "noncurrent_version_expiration_days must be at least 1."
  }
}
