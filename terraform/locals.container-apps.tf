locals {
  # Built by hand: the container's `id` is the data-plane URL, which a role
  # assignment rejects.
  profile_container_scope = "${azurerm_storage_account.this.id}/blobServices/default/containers/${azurerm_storage_container.profile.name}"
  jobs_container_scope    = "${azurerm_storage_account.this.id}/blobServices/default/containers/${azurerm_storage_container.jobs.name}"

  # A placeholder: Terraform only needs an image to create the app and jobs,
  # and `make deploy` owns it after that (ignore_changes). A job or app that is
  # replaced comes back on this, so run `make deploy` after such an apply.
  image = "ghcr.io/jay-withers/dev-containers/placeholder:latest"

  target_port = 8000

  # The smallest size Container Apps accepts; the app is bound by cold start, not CPU.
  container_cpu    = 0.25
  container_memory = "0.5Gi"

  # checkov:skip=CKV_SECRET_6: the secret's name, not its value.
  microsoft_sign_in_key_secret = "microsoft-sign-in-key"

  # Not secrets: those are resolved from Key Vault at runtime.
  common_env = {
    AZURE_CLIENT_ID                       = azurerm_user_assigned_identity.this.client_id
    KEY_VAULT_URI                         = azurerm_key_vault.this.vault_uri
    APPLICATIONINSIGHTS_CONNECTION_STRING = data.azurerm_application_insights.platform.connection_string
    ENVIRONMENT                           = var.environment
    # IMAGE_TAG is set by `make deploy`: the placeholder has no release tag.
    PROFILE_CONTAINER_URL = "${azurerm_storage_account.this.primary_blob_endpoint}${azurerm_storage_container.profile.name}"
    JOBS_CONTAINER_URL    = "${azurerm_storage_account.this.primary_blob_endpoint}${azurerm_storage_container.jobs.name}"
    AI_ENDPOINT           = azurerm_cognitive_account.this.endpoint
  }

  # The R2 keys and the drill key are in Key Vault, not here.
  backup_env = merge(local.common_env, {
    BACKUP_BUCKET        = var.backup_bucket
    BACKUP_R2_ENDPOINT   = var.backup_r2_endpoint
    BACKUP_AGE_RECIPIENT = var.backup_age_recipient
  })
}
