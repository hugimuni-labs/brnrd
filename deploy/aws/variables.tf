variable "deployment_mode" {
  type    = string
  default = "production"
  validation {
    condition     = contains(["production", "shadow"], var.deployment_mode)
    error_message = "Use production or shadow."
  }
}

variable "name" {
  type = string
  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{0,22}[a-z0-9]$", var.name))
    error_message = "Use 2–24 lowercase letters, digits or hyphens, starting with a letter."
  }
}

variable "certificate_arn" {
  type    = string
  default = null
  validation {
    condition     = var.certificate_arn == null || can(regex("^arn:aws:acm:eu-west-3:[0-9]{12}:certificate/", var.certificate_arn))
    error_message = "Provide an issued Paris ACM certificate."
  }
}

variable "ingress_ipv4_cidrs" {
  type    = set(string)
  default = []
  validation {
    condition = alltrue([
      for cidr in var.ingress_ipv4_cidrs : can(cidrnetmask(cidr)) && !endswith(cidr, "/0")
    ])
    error_message = "Provide IPv4 CIDRs for the edge and authorized probes."
  }
}

variable "image_digest" {
  type    = string
  default = "sha256:0000000000000000000000000000000000000000000000000000000000000000"
  validation {
    condition     = can(regex("^sha256:[0-9a-f]{64}$", var.image_digest))
    error_message = "Provide an immutable ECR image digest."
  }
}

variable "desired_count" {
  type    = number
  default = 0
  validation {
    condition     = contains([0, 1], var.desired_count)
    error_message = "Use zero for bootstrap or maintenance and one for service."
  }
}

variable "postgres_version" {
  type        = string
  description = "RDS-supported PostgreSQL major version, selected after inventorying the source."
  validation {
    condition     = can(regex("^(15|16|17|18)$", var.postgres_version))
    error_message = "Select PostgreSQL major version 15–18 after checking RDS availability."
  }
}

variable "database_instance_class" {
  type    = string
  default = "db.t4g.micro"
}

variable "database_storage_gib" {
  type    = number
  default = 20
  validation {
    condition     = var.database_storage_gib >= 20 && floor(var.database_storage_gib) == var.database_storage_gib
    error_message = "Provide an integer storage allocation of at least 20 GiB."
  }
}

variable "environment" {
  type        = map(string)
  default     = {}
  description = "Plain runtime configuration only. This map is stored in Terraform state and the task definition."
  validation {
    condition     = !contains(keys(var.environment), "BRNRD_DATABASE_URL") && !contains(keys(var.environment), "PORT")
    error_message = "The database URL is a secret reference. The container port is fixed."
  }
}

variable "secret_arns" {
  type        = map(string)
  description = "One Secrets Manager ARN per runtime variable, including the application database URL. Supply references only."
  validation {
    condition = contains(keys(var.secret_arns), "BRNRD_DATABASE_URL") && alltrue([
      for name, arn in var.secret_arns : can(regex("^[A-Z_][A-Z0-9_]*$", name)) &&
      can(regex("^arn:aws:secretsmanager:eu-west-3:[0-9]{12}:secret:[a-zA-Z0-9/_+=.@-]+-[a-zA-Z0-9]{6}$", arn))
    ])
    error_message = "Provide full Paris Secrets Manager ARNs, including BRNRD_DATABASE_URL."
  }
}
