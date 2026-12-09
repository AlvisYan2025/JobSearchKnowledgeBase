output "url" {
  description = "Address of the API at the load balancer. Point your own domain at load_balancer_dns_name to use the certificate's name instead."
  value       = "${local.https ? "https" : "http"}://${aws_lb.this.dns_name}"
}

output "load_balancer_dns_name" {
  description = "DNS name of the load balancer, the target for a CNAME or alias record."
  value       = aws_lb.this.dns_name
}

output "load_balancer_zone_id" {
  description = "Hosted zone of the load balancer, for a Route 53 alias record."
  value       = aws_lb.this.zone_id
}

output "ecr_repository_name" {
  description = "Name of the image registry."
  value       = aws_ecr_repository.this.name
}

output "ecr_repository_url" {
  description = "Address images are pushed to."
  value       = aws_ecr_repository.this.repository_url
}

output "ecr_repository_arn" {
  description = "ARN of the image registry."
  value       = aws_ecr_repository.this.arn
}

output "cluster_name" {
  description = "Name of the ECS cluster."
  value       = aws_ecs_cluster.this.name
}

output "cluster_arn" {
  description = "ARN of the ECS cluster."
  value       = aws_ecs_cluster.this.arn
}

output "service_name" {
  description = "Name of the ECS service."
  value       = aws_ecs_service.api.name
}

output "service_arn" {
  description = "ARN of the ECS service."
  value       = aws_ecs_service.api.arn
}

output "api_task_family" {
  description = "Task definition family of the API."
  value       = aws_ecs_task_definition.api.family
}

output "migrate_task_family" {
  description = "Task definition family of the database migration task."
  value       = aws_ecs_task_definition.migrate.family
}

output "container_name" {
  description = "Name of the API container inside its task definition."
  value       = local.container_name
}

output "task_security_group_id" {
  description = "Security group of the tasks."
  value       = aws_security_group.tasks.id
}

output "task_subnet_ids" {
  description = "Subnets the tasks run in."
  value       = var.task_subnet_ids
}

output "assign_public_ip" {
  description = "Whether tasks get a public IP address."
  value       = var.assign_public_ip
}

output "execution_role_arn" {
  description = "Role ECS uses to start tasks."
  value       = aws_iam_role.execution.arn
}

output "task_role_arn" {
  description = "Role the application runs as."
  value       = aws_iam_role.task.arn
}

output "log_group_name" {
  description = "CloudWatch log group of the application."
  value       = aws_cloudwatch_log_group.this.name
}
