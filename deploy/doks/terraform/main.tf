terraform {
  required_version = ">= 1.10, < 2.0"
  required_providers {
    digitalocean = {
      source  = "digitalocean/digitalocean"
      version = "~> 2.109.0"
    }
  }
}

variable "admin_cidrs" {
  description = "IPv4 CIDRs allowed to reach the Kubernetes API. An empty set allows hosted GitHub runners and relies on Kubernetes authentication and RBAC."
  type        = set(string)
  default     = []
}

variable "worker_count" {
  description = "Minimum CPU workers. Two lets the volume move to a surviving worker."
  type        = number
  default     = 2
  validation {
    condition     = var.worker_count >= 1 && floor(var.worker_count) == var.worker_count
    error_message = "Provide a positive number of workers."
  }
}

variable "worker_max_count" {
  description = "Maximum CPU workers. Equal to worker_count disables autoscaling."
  type        = number
  default     = 3
  validation {
    condition     = var.worker_max_count >= var.worker_count && floor(var.worker_max_count) == var.worker_max_count
    error_message = "Provide a whole number greater than or equal to worker_count."
  }
}

variable "kubernetes_minor" {
  description = "DOKS minor version. Always advance this explicitly after testing the next minor."
  type        = string
  default     = "1.36."
}

data "digitalocean_kubernetes_versions" "supported" {
  version_prefix = var.kubernetes_minor
}

resource "digitalocean_kubernetes_cluster" "brumesh" {
  name          = "brumesh-production"
  region        = "ams3"
  version       = data.digitalocean_kubernetes_versions.supported.latest_version
  ha            = true
  auto_upgrade  = true
  surge_upgrade = true
  tags          = ["brumesh", "production"]

  maintenance_policy {
    day        = "sunday"
    start_time = "03:00"
  }

  control_plane_firewall {
    enabled           = length(var.admin_cidrs) > 0
    allowed_addresses = var.admin_cidrs
  }

  node_pool {
    name       = "brumesh-cpu"
    size       = "s-4vcpu-8gb"
    node_count = var.worker_count
    auto_scale = var.worker_max_count > var.worker_count
    min_nodes  = var.worker_max_count > var.worker_count ? var.worker_count : null
    max_nodes  = var.worker_max_count > var.worker_count ? var.worker_max_count : null
  }

  lifecycle {
    prevent_destroy = true
  }
}

output "cluster_id" {
  value = digitalocean_kubernetes_cluster.brumesh.id
}
