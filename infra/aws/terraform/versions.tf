terraform {
  required_version = ">= 1.6"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.60"
    }
  }
  # Keep state somewhere safe for anything beyond a demo, e.g.:
  # backend "s3" { bucket = "<your-state-bucket>" key = "rbi-rag/terraform.tfstate" region = "ap-south-1" }
}

provider "aws" {
  region = var.region
  default_tags {
    tags = { Project = var.name, ManagedBy = "terraform" }
  }
}
