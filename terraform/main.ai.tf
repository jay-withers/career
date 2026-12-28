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

  # Azure refuses new accounts in West Europe, the other region policy allows.
  location = data.azurerm_resource_group.this.location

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
    format = "OpenAI"
    # The only small model North Europe offers with EU-only processing.
    name    = "gpt-5.4-nano"
    version = "2026-03-17"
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
