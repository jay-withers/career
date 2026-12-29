output "resource_group_name" {
  description = "This project's resource group."
  value       = data.azurerm_resource_group.this.name
}

# The custom domain: `latest_revision_fqdn` changes with every revision.
output "app_url" {
  description = "The application's stable HTTPS URL. Bookmark this one; it survives deploys."
  value       = "https://${azurerm_container_app_custom_domain.career.name}"
}

output "container_app_name" {
  description = "Name of the container app, which `make deploy` passes to `az containerapp update`."
  value       = azurerm_container_app.this.name
}

output "container_app_job_name" {
  description = "Name of the daily pipeline job, which `make deploy` passes to `az containerapp job update`."
  value       = azurerm_container_app_job.pipeline.name
}

output "backup_job_name" {
  description = "Name of the nightly backup job, for `make deploy` and for starting a run by hand with `az containerapp job start`."
  value       = azurerm_container_app_job.backup.name
}

output "backup_bucket" {
  description = "The backup job's R2 bucket, which `make deploy` sets on it alongside the image."
  value       = var.backup_bucket
}

output "backup_r2_endpoint" {
  description = "The backup bucket's S3 endpoint, which `make deploy` sets on the backup job."
  value       = var.backup_r2_endpoint
}

output "backup_age_recipient" {
  description = "The owner's age public key, which `make deploy` sets on the backup job."
  value       = var.backup_age_recipient
}

output "digest_job_name" {
  description = "Name of the weekly digest job, which `make deploy` also passes to `az containerapp job update`."
  value       = azurerm_container_app_job.digest.name
}

output "key_vault_name" {
  description = "Key Vault name, for populating secrets with `az keyvault secret set`."
  value       = azurerm_key_vault.this.name
}

output "identity_client_id" {
  description = "Client ID of the workload identity, which the container receives as `AZURE_CLIENT_ID` and uses to reach Key Vault and both blob containers."
  value       = azurerm_user_assigned_identity.this.client_id
}

# `make deploy` pushes this: `common_env` is under `ignore_changes`.
output "profile_container_url" {
  description = "Blob container holding the career profile, for `make deploy` and for `make show` run locally."
  value       = "${azurerm_storage_account.this.primary_blob_endpoint}${azurerm_storage_container.profile.name}"
}

output "jobs_container_url" {
  description = "Blob container holding the cached job listings, market insights and advancement guidance."
  value       = "${azurerm_storage_account.this.primary_blob_endpoint}${azurerm_storage_container.jobs.name}"
}

output "identity_principal_id" {
  description = "Principal ID of the workload identity, which the Microsoft app registration trusts (`make microsoft-sign-in`)."
  value       = azurerm_user_assigned_identity.this.principal_id
}

output "microsoft_client_id" {
  description = "Client ID of the Microsoft app registration, which `make deploy` sets on the app. Empty while signing in with Microsoft is off."
  value       = var.microsoft_client_id
}

output "microsoft_tenant_id" {
  description = "The Entra tenant people sign in to, which `make deploy` sets on the app."
  value       = data.azurerm_client_config.current.tenant_id
}

output "microsoft_allowed_object_ids" {
  description = "Who may sign in with Microsoft, which `make deploy` sets on the app. Sensitive, to stay out of a public PR's plan."
  value       = join(",", distinct(concat(var.key_vault_administrator_object_ids, var.microsoft_guest_object_ids)))
  sensitive   = true
}

output "microsoft_sign_in_key_secret" {
  description = "Name of the container app secret `make deploy` maps to `MICROSOFT_SIGN_IN_KEY`. Missing until the secret exists."
  value       = local.microsoft_sign_in_key_secret

  depends_on = [azurerm_container_app.this]
}

output "ai_endpoint" {
  description = "Endpoint of the Azure OpenAI account, for `make deploy` to set on the app and the pipeline and digest jobs."
  value       = azurerm_cognitive_account.this.endpoint
}
