variable "aws_region" {
  description = "AWS region for the deployment."
  type        = string
  default     = "us-east-1"
}

variable "project_name" {
  description = "Short name used to tag AWS resources."
  type        = string
  default     = "dfsha"
}

variable "environment" {
  description = "Deployment environment tag."
  type        = string
  default     = "academic-demo"
}

variable "instance_profile_name" {
  description = "Existing EC2 instance profile with AmazonSSMManagedInstanceCore permissions."
  type        = string

  validation {
    condition     = length(trimspace(var.instance_profile_name)) > 0
    error_message = "Set instance_profile_name to an existing EC2 instance profile that grants Systems Manager access."
  }
}

variable "source_repository" {
  description = "Public Git repository cloned by the EC2 bootstrap script."
  type        = string
  default     = "https://github.com/Valenciavm/DFS.git"
}

variable "source_ref" {
  description = "Branch, tag, or commit checked out by EC2 bootstrap."
  type        = string
  default     = "main"
}

variable "vpc_cidr" {
  description = "IPv4 range for the deployment VPC."
  type        = string
  default     = "10.42.0.0/16"
}

variable "namenode_instance_type" {
  description = "EC2 instance type for each NameNode."
  type        = string
  default     = "t3.small"
}

variable "datanode_instance_type" {
  description = "EC2 instance type for each DataNode."
  type        = string
  default     = "t3.small"
}

variable "client_instance_type" {
  description = "EC2 instance type for the interactive client."
  type        = string
  default     = "t3.small"
}

variable "datanode_volume_size_gib" {
  description = "Persistent encrypted EBS block volume size for each DataNode."
  type        = number
  default     = 20

  validation {
    condition     = var.datanode_volume_size_gib >= 10
    error_message = "DataNode block volumes must be at least 10 GiB."
  }
}

variable "postgres_instance_class" {
  description = "RDS PostgreSQL instance class. Use a class allowed by the AWS account."
  type        = string
  default     = "db.t3.micro"
}

variable "postgres_engine_version" {
  description = "Optional exact RDS PostgreSQL engine version. Empty uses the AWS regional default."
  type        = string
  default     = ""
}

variable "postgres_database_name" {
  description = "Initial PostgreSQL database name."
  type        = string
  default     = "dfsha"
}

variable "postgres_master_username" {
  description = "RDS administrative username. Use only for this academic deployment."
  type        = string
  default     = "dfshaadmin"
}

variable "postgres_master_password" {
  description = "RDS administrative password. Terraform state contains this value; protect the state."
  type        = string
  sensitive   = true

  validation {
    condition     = length(var.postgres_master_password) >= 16
    error_message = "Use an RDS password containing at least 16 characters."
  }
}

variable "postgres_multi_az" {
  description = "Enable RDS Multi-AZ. It is disabled by default to limit academic-demo cost."
  type        = bool
  default     = false
}

variable "postgres_backup_retention_days" {
  description = "Automated RDS backup retention in days."
  type        = number
  default     = 1

  validation {
    condition     = var.postgres_backup_retention_days >= 0 && var.postgres_backup_retention_days <= 35
    error_message = "RDS backup retention must be between 0 and 35 days."
  }
}
