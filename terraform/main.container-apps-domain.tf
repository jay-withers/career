# DNS is the `career` entry in jay-withers/cloudflare. The binding itself
# (SniEnabled, made once) lives outside config: the provider can't set a
# managed certificate's id, so both arguments are ignored.
resource "azurerm_container_app_custom_domain" "career" {
  name             = local.custom_domain
  container_app_id = azurerm_container_app.this.id

  lifecycle {
    ignore_changes = [certificate_binding_type, container_app_environment_certificate_id]
  }
}

# Domain-validated, through the CNAME already in Cloudflare.
resource "azurerm_container_app_environment_managed_certificate" "career" {
  name                         = "cacert-${var.project_name}-${var.environment}"
  container_app_environment_id = data.azurerm_container_app_environment.platform.id
  subject_name                 = local.custom_domain
  domain_control_validation    = "CNAME"

  tags = local.tags

  # Azure needs the hostname registered on an app before it issues the certificate.
  depends_on = [azurerm_container_app_custom_domain.career]
}
