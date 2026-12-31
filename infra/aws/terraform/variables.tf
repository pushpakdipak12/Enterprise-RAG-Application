variable "name" {
  description = "Name prefix for every resource"
  type        = string
  default     = "rbi-rag"
}

variable "region" {
  description = "AWS region (ap-south-1 = Mumbai)"
  type        = string
  default     = "ap-south-1"
}

variable "image_tag" {
  description = "Tag of the image in the ECR repository this creates (push it first: see README step F3)"
  type        = string
  default     = "latest"
}

variable "cpu" {
  description = "Fargate task CPU units (1024 = 1 vCPU)"
  type        = number
  default     = 1024
}

variable "memory" {
  description = "Fargate task memory in MiB (the embedding and reranker models need about 1.5 GB)"
  type        = number
  default     = 2048
}

variable "desired_count" {
  description = "Running tasks. Keep 1 unless QDRANT_URL points at Qdrant Cloud and DATABASE_URL at Postgres (the default here)."
  type        = number
  default     = 1
}

variable "qdrant_url" {
  description = "Your Qdrant Cloud cluster URL, e.g. https://xyz.ap-south-1-0.aws.cloud.qdrant.io:6333"
  type        = string
}

variable "allowed_cidrs" {
  description = "Who may reach the load balancer. Narrow this to your own IP for a demo, e.g. [\"203.0.113.7/32\"]"
  type        = list(string)
  default     = ["0.0.0.0/0"]
}

variable "certificate_arn" {
  description = "ACM certificate ARN for HTTPS on the load balancer (empty = HTTP only, demo use)"
  type        = string
  default     = ""
}

variable "create_rds" {
  description = "Create a small RDS Postgres for the SQL tool (else the app uses its read-only SQLite copy)"
  type        = bool
  default     = false
}

variable "rds_instance_class" {
  type    = string
  default = "db.t4g.micro"
}

variable "optional_secrets" {
  description = "Extra secrets to create and pass to the app, e.g. [\"GEMINI_API_KEY\", \"DATABASE_URL\", \"ADMIN_DATABASE_URL\", \"METRICS_TOKEN\"]"
  type        = list(string)
  default     = []
}

variable "secret_recovery_days" {
  description = "Days a deleted secret can be restored (0 = delete at once on terraform destroy)"
  type        = number
  default     = 0
}

variable "log_retention_days" {
  type    = number
  default = 14
}

variable "extra_env" {
  description = "Plain (non-secret) settings for the app, e.g. { GROQ_MODEL = \"llama-3.3-70b-versatile\" }"
  type        = map(string)
  default     = {}
}
