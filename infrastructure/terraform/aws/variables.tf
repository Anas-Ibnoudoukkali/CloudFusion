variable "kubernetes_version" {
  description = "An EKS standard-support Kubernetes minor available in eu-west-3 (for example 1.xx)."
  type        = string

  validation {
    condition     = can(regex("^1\\.[0-9]+$", var.kubernetes_version))
    error_message = "Use the EKS major.minor version."
  }
}

variable "instance_type" {
  description = "An available x86_64 EC2 instance type. The default has 2 vCPU and 4 GiB RAM."
  type        = string
  default     = "t3a.medium"
}

variable "api_endpoint_cidrs" {
  description = "Public IPv4 CIDRs for the administrator and cloud deployment agent's egress."
  type        = set(string)

  validation {
    condition = length(var.api_endpoint_cidrs) > 0 && alltrue([
      for cidr in var.api_endpoint_cidrs :
      can(cidrnetmask(cidr)) && try(tonumber(split("/", cidr)[1]) >= 8, false)
    ])
    error_message = "Supply explicit IPv4 CIDRs (/8 or narrower). Prefer /32 addresses."
  }
}

variable "cluster_role_arn" {
  description = "ARN of the administrator-created EKS service role."
  type        = string
}

variable "worker_role_arn" {
  description = "ARN of the administrator-created EC2 worker role."
  type        = string
}

variable "cluster_admin_principal_arn" {
  description = "Permanent IAM role ARN for the operator that bootstraps Kubernetes RBAC."
  type        = string
}

variable "deployment_principal_arn" {
  description = "Permanent, separate IAM role ARN used by the cloud deployment agent."
  type        = string
}
