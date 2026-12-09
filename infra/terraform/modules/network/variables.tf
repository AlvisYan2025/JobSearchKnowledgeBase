variable "name" {
  description = "Prefix for resource names, e.g. \"jobkb-dev\"."
  type        = string
}

variable "vpc_cidr" {
  description = "Address range of the VPC. Must be a /16 to /20 so twelve subnets fit."
  type        = string
  default     = "10.0.0.0/16"

  validation {
    condition     = can(cidrhost(var.vpc_cidr, 0)) && tonumber(split("/", var.vpc_cidr)[1]) <= 20
    error_message = "vpc_cidr must be a valid IPv4 CIDR block of size /20 or larger."
  }
}

variable "az_count" {
  description = "Number of availability zones to spread subnets over. RDS and the load balancer need at least two."
  type        = number
  default     = 2

  validation {
    condition     = var.az_count >= 2 && var.az_count <= 4
    error_message = "az_count must be between 2 and 4."
  }
}

variable "enable_nat_gateway" {
  description = "Give the private subnets outbound internet access through a NAT gateway (about 32 USD per month plus traffic). When false, run tasks in the public subnets instead."
  type        = bool
  default     = true
}
