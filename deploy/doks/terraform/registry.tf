resource "digitalocean_container_registry" "brumesh" {
  name                   = "brumesh-insight-ams3"
  subscription_tier_slug = "basic"
  region                 = "ams3"

  lifecycle {
    prevent_destroy = true
  }
}

output "registry" {
  value = digitalocean_container_registry.brumesh.endpoint
}
