output "role_arn" {
  description = "Role for the deploy workflow to assume."
  value       = aws_iam_role.this.arn
}

output "oidc_provider_arn" {
  description = "The GitHub OIDC provider in use. Pass it to other environments in the same account."
  value       = local.oidc_provider_arn
}
