terraform {
  required_version = ">= 1.8"
  required_providers {
    digitalocean = {
      source  = "digitalocean/digitalocean"
      version = "~> 2.109.0"
    }
  }
}

variable "admin_cidrs" {
  type        = list(string)
  description = "IPv4 or IPv6 CIDRs allowed to connect over SSH."
  validation {
    condition     = length(var.admin_cidrs) > 0 && alltrue([for cidr in var.admin_cidrs : can(cidrhost(cidr, 0)) && !endswith(cidr, "/0")])
    error_message = "Provide at least one restricted SSH CIDR."
  }
}

variable "admin_public_key" {
  type        = string
  description = "Public key for the dedicated deploy administrator."
}

variable "publish_dns" {
  type    = bool
  default = true
}

variable "legacy_relay_enabled" {
  description = "Keep the historical relay. Disable only after the DNS cutover, a Droplet snapshot and a verified DOKS release."
  type        = bool
  default     = true
}

variable "legacy_volume_enabled" {
  description = "Keep a historical Droplet volume managed when one still exists. Set false when it has already been removed."
  type        = bool
  default     = true
}

variable "origin_ipv4_override" {
  description = "IPv4 du load balancer DOKS après validation de la nouvelle origine."
  type        = string
  default     = null
  validation {
    condition     = var.origin_ipv4_override == null || can(cidrnetmask("${var.origin_ipv4_override}/32"))
    error_message = "Indiquez une adresse IPv4 valide."
  }
}

locals {
  name   = "brumesh-insight"
  region = "ams3"
  domain = "bemeshlink.app"
  host   = "brumesh"
  bucket = "brumesh-arborisis-history"
  mesh_hosts = toset([
    for region in values(jsondecode(file("${path.module}/../../meshinsight/belgium-regions.json"))) :
    region.host if region.host != local.host
  ])
}

resource "digitalocean_ssh_key" "admin" {
  name       = "${local.name}-deploy"
  public_key = var.admin_public_key
}

resource "digitalocean_tag" "app" {
  name = local.name
}

resource "digitalocean_firewall" "app" {
  name = local.name
  tags = [digitalocean_tag.app.name]

  inbound_rule {
    protocol         = "tcp"
    port_range       = "22"
    source_addresses = var.admin_cidrs
  }
  dynamic "inbound_rule" {
    for_each = toset(["80", "443"])
    content {
      protocol         = "tcp"
      port_range       = inbound_rule.value
      source_addresses = ["0.0.0.0/0", "::/0"]
    }
  }
  # WireGuard relay to the home origin, which has no public address (relay.sh).
  inbound_rule {
    protocol         = "udp"
    port_range       = "51820"
    source_addresses = ["0.0.0.0/0", "::/0"]
  }
  dynamic "outbound_rule" {
    for_each = toset(["tcp", "udp"])
    content {
      protocol              = outbound_rule.value
      port_range            = "all"
      destination_addresses = ["0.0.0.0/0", "::/0"]
    }
  }
  outbound_rule {
    protocol              = "icmp"
    destination_addresses = ["0.0.0.0/0", "::/0"]
  }
}

moved {
  from = digitalocean_droplet.app
  to   = digitalocean_droplet.app[0]
}

resource "digitalocean_droplet" "app" {
  count       = var.legacy_relay_enabled ? 1 : 0
  name        = local.name
  region      = local.region
  size        = "s-4vcpu-8gb-amd"
  resize_disk = false
  image       = "ubuntu-24-04-x64"
  ssh_keys    = [digitalocean_ssh_key.admin.fingerprint]
  tags        = [digitalocean_tag.app.name]
  monitoring  = true
  backups     = true
  user_data   = file("${path.module}/cloud-init.yml")
  backup_policy {
    plan    = "weekly"
    weekday = "SUN"
    hour    = 4
  }
  depends_on = [digitalocean_firewall.app]
}

moved {
  from = digitalocean_volume.data
  to   = digitalocean_volume.data[0]
}

resource "digitalocean_volume" "data" {
  count                   = var.legacy_volume_enabled ? 1 : 0
  name                    = "${local.name}-data"
  region                  = local.region
  size                    = 50
  initial_filesystem_type = "ext4"
  description             = "SQLite collector, audit history and dashboard snapshots"
  tags                    = [digitalocean_tag.app.name]
  lifecycle {
    prevent_destroy = true
  }
}

moved {
  from = digitalocean_volume_attachment.data
  to   = digitalocean_volume_attachment.data[0]
}

resource "digitalocean_volume_attachment" "data" {
  count      = var.legacy_relay_enabled && var.legacy_volume_enabled ? 1 : 0
  droplet_id = digitalocean_droplet.app[0].id
  volume_id  = digitalocean_volume.data[0].id
}

resource "digitalocean_reserved_ip" "public" {
  region = local.region
}

moved {
  from = digitalocean_reserved_ip_assignment.public
  to   = digitalocean_reserved_ip_assignment.public[0]
}

resource "digitalocean_reserved_ip_assignment" "public" {
  count      = var.legacy_relay_enabled ? 1 : 0
  ip_address = digitalocean_reserved_ip.public.ip_address
  droplet_id = digitalocean_droplet.app[0].id
  depends_on = [digitalocean_volume_attachment.data]
}

resource "digitalocean_record" "app" {
  count  = var.publish_dns ? 1 : 0
  domain = local.domain
  type   = "A"
  name   = local.host
  value  = coalesce(var.origin_ipv4_override, digitalocean_reserved_ip.public.ip_address)
  ttl    = 300
}

resource "digitalocean_record" "regions" {
  for_each = var.publish_dns ? local.mesh_hosts : toset([])
  domain   = local.domain
  type     = "A"
  name     = each.key
  value    = coalesce(var.origin_ipv4_override, digitalocean_reserved_ip.public.ip_address)
  ttl      = 300
}

resource "digitalocean_spaces_bucket" "history" {
  name          = local.bucket
  region        = local.region
  acl           = "private"
  force_destroy = false

  versioning {
    enabled = true
  }
  lifecycle_rule {
    id                                     = "rotate-operational-snapshots"
    enabled                                = true
    prefix                                 = "snapshots/"
    abort_incomplete_multipart_upload_days = 7
    expiration {
      days = 7
    }
    noncurrent_version_expiration {
      days = 7
    }
  }
  lifecycle_rule {
    id                                     = "retain-current-archive"
    enabled                                = true
    prefix                                 = "current/"
    abort_incomplete_multipart_upload_days = 7
    noncurrent_version_expiration {
      days = 1
    }
  }
  lifecycle {
    prevent_destroy = true
  }
}

resource "digitalocean_spaces_key" "archive" {
  name = "${local.name}-archive"
  grant {
    bucket     = digitalocean_spaces_bucket.history.name
    permission = var.legacy_relay_enabled ? "readwrite" : "read"
  }
}

output "droplet_ipv4" {
  value = one(digitalocean_droplet.app[*].ipv4_address)
}
output "public_ipv4" {
  value = coalesce(var.origin_ipv4_override, digitalocean_reserved_ip.public.ip_address)
}
output "bucket" {
  value = digitalocean_spaces_bucket.history.name
}
output "spaces_endpoint" {
  value = "https://${local.region}.digitaloceanspaces.com"
}
output "archive_key" {
  sensitive = true
  value = {
    id     = digitalocean_spaces_key.archive.access_key
    secret = digitalocean_spaces_key.archive.secret_key
  }
}
