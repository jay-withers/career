# The model behind the advancement guidance, called as the app's identity.
resource "azurerm_cognitive_account" "this" {
  # checkov:skip=CKV_AZURE_134: public access stays enabled, for the same reason
  #   as the Key Vault. Calls need an Entra token and the role below.
  # checkov:skip=CKV2_AZURE_22: platform-managed keys. Nothing is stored here.
  # checkov:skip=CKV_AZURE_238: no identity. It reaches no other resource.
  # checkov:skip=CKV_AZURE_247: no outbound calls to restrict: the app sends
  #   text only, never a URL to fetch.
  name                = local.names.ai_account
  resource_group_name = data.azurerm_resource_group.this.name

  # North Europe, where the rest is, has no small model with EU-only processing.
  location = "westeurope"

  kind     = "OpenAI"
  sku_name = "S0"

  # Entra ID sign-in only works on a custom subdomain.
  custom_subdomain_name = local.names.ai_account

  # Entra ID only: no key to leak.
  local_auth_enabled = false

  tags = local.tags
}

resource "azurerm_cognitive_deployment" "guidance" {
  name                 = "guidance"
  cognitive_account_id = azurerm_cognitive_account.this.id

  model {
    format  = "OpenAI"
    name    = "gpt-6-luna"
    version = "2026-09-22"
  }

  sku {
    # Keeps processing in the EU. A Global type may process prompts anywhere.
    name = "DataZoneStandard"
    # Thousands of tokens a minute: a rate limit, not a charge.
    capacity = 10
  }

  # The default would move to a new model whenever Azure changes its default.
  version_upgrade_option = "OnceCurrentVersionExpired"
}

resource "azurerm_role_assignment" "identity_openai_user" {
  scope                = azurerm_cognitive_account.this.id
  role_definition_name = "Cognitive Services OpenAI User"
  principal_id         = azurerm_user_assigned_identity.this.principal_id
  # Stated: looking up a just-created identity fails intermittently.
  principal_type = "ServicePrincipal"
}
