output "url" {
  description = "Open this once the task is healthy"
  value       = "${local.https ? "https" : "http"}://${aws_lb.app.dns_name}"
}

output "ecr_repository_url" {
  value = aws_ecr_repository.app.repository_url
}

output "cluster" {
  value = aws_ecs_cluster.this.name
}

output "service" {
  value = aws_ecs_service.app.name
}

output "task_definition" {
  value = aws_ecs_task_definition.app.family
}

output "subnets" {
  value = join(",", data.aws_subnets.default.ids)
}

output "task_security_group" {
  value = aws_security_group.task.id
}

output "secrets_to_fill" {
  description = "Put real values with: aws secretsmanager put-secret-value --secret-id <name> --secret-string '<value>'"
  value       = [for s in aws_secretsmanager_secret.app : s.name]
}

output "rds_endpoint" {
  value = var.create_rds ? aws_db_instance.pg[0].address : null
}

output "rds_master_secret_arn" {
  description = "RDS's own secret with the postgres password (for ADMIN_DATABASE_URL)"
  value       = var.create_rds ? aws_db_instance.pg[0].master_user_secret[0].secret_arn : null
}
