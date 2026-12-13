variable "compartment_id" {
  description = "OCID of the existing CloudFusion compartment."
  type        = string

  validation {
    condition     = can(regex("^ocid1\\.compartment\\.", var.compartment_id))
    error_message = "Supply the existing compartment OCID."
  }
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

variable "kubernetes_version" {
  description = "Exact OKE version (v1.x.y) verified in Casablanca for both the cluster and worker image."
  type        = string

  validation {
    condition     = can(regex("^v1\\.[0-9]+\\.[0-9]+$", var.kubernetes_version))
    error_message = "Use the v1.x.y version returned by OKE."
  }
}

variable "availability_domain" {
  description = "Tenancy-specific Casablanca availability-domain name."
  type        = string
}

variable "worker_shape" {
  description = "Verified x86_64 E5 Flex shape for Casablanca."
  type        = string
  default     = "VM.Standard.E5.Flex"

  validation {
    condition     = var.worker_shape == "VM.Standard.E5.Flex"
    error_message = "Use the verified x86_64 VM.Standard.E5.Flex worker shape."
  }
}

variable "worker_image_id" {
  description = "OCID of an OKE-listed x86_64 Oracle Linux 9.8 worker image for the selected Kubernetes version in Casablanca."
  type        = string

  validation {
    condition     = can(regex("^ocid1\\.image\\.", var.worker_image_id))
    error_message = "Supply a compatible image OCID."
  }
}

variable "worker_ocpus" {
  description = "OCPUs for the single x86_64 worker."
  type        = number
  default     = 1

  validation {
    condition     = var.worker_ocpus >= 1 && floor(var.worker_ocpus) == var.worker_ocpus
    error_message = "Choose a positive whole number of OCPUs supported by the shape."
  }
}

variable "worker_memory_gib" {
  description = "Memory for the single x86_64 worker in GiB."
  type        = number
  default     = 4

  validation {
    condition     = var.worker_memory_gib >= 1 && floor(var.worker_memory_gib) == var.worker_memory_gib
    error_message = "Choose a positive whole number of GiB supported by the shape."
  }
}
