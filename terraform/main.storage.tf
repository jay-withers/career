# The profile and the job cache: small JSON documents, read and written whole.
resource "azurerm_storage_account" "this" {
  # prevent_destroy: profile.json is edited by hand and can't be rebuilt.
  #
  # checkov:skip=CKV_AZURE_206: LRS on purpose. LRS is already eleven nines of
  #   durability within the region; the realistic risk to these documents is a
  #   bad write or an accidental delete, which versioning and the retention
  #   policies below cover and which geo-redundancy would not.
  # checkov:skip=CKV_AZURE_59: public network access stays enabled, for the
  #   same reason as the Key Vault — a scale-to-zero container app on a
  #   Consumption-only shared environment has neither a VNet to peer nor a
  #   static egress IP to allow.
  # checkov:skip=CKV_AZURE_33: no queues are used, so queue logging has
  #   nothing to log.
  # checkov:skip=CKV2_AZURE_1: platform-managed keys. A CMK needs a second Key
  #   Vault key, rotation and a managed identity grant on it, to protect a
  #   personal career profile and some cached job postings.
  # checkov:skip=CKV2_AZURE_32: no private endpoint, as above.
  # checkov:skip=CKV2_AZURE_33: no private endpoint, as above.
  # checkov:skip=CKV2_AZURE_47: public access as above.
  # A unique suffix: storage account names are global, and "stcareerdev" was taken.
  name                = local.names.storage_account
  resource_group_name = data.azurerm_resource_group.this.name
  location            = data.azurerm_resource_group.this.location

  account_tier             = "Standard"
  account_kind             = "StorageV2"
  account_replication_type = "LRS"

  min_tls_version                 = "TLS1_2"
  https_traffic_only_enabled      = true
  allow_nested_items_to_be_public = false
  public_network_access           = "Enabled"

  # Entra ID only: no key or SAS to leak.
  shared_access_key_enabled = false

  blob_properties {
    # Every save becomes a version: the undo the app doesn't otherwise have.
    versioning_enabled = true

    delete_retention_policy {
      days = 30
    }
    container_delete_retention_policy {
      days = 30
    }
  }

  lifecycle {
    prevent_destroy = true
  }

  tags = local.tags
}

# The lock also stops a portal or CLI delete. The pipeline can create it but not
# remove it; that is github-repos' manual-remove-lock workflow.
resource "azurerm_management_lock" "account" {
  name       = "lock-${azurerm_storage_account.this.name}"
  scope      = azurerm_storage_account.this.id
  lock_level = "CanNotDelete"
  notes      = "The career profile and job listings cache: the profile cannot be rebuilt. Remove with github-repos' manual-remove-lock."
}

# tflint-ignore: azurerm_resources_missing_prevent_destroy
resource "azurerm_storage_container" "profile" {
  # No prevent_destroy: the account above already blocks the destroy.
  #
  # checkov:skip=CKV2_AZURE_21: no blob read logging. It would land in the
  #   shared Log Analytics workspace, whose `daily_quota_gb = 0.15` is split
  #   across every tenant on the platform — spent on recording that a page
  #   load read one file.
  name                  = "profile"
  storage_account_id    = azurerm_storage_account.this.id
  container_access_type = "private"
}

# tflint-ignore: azurerm_resources_missing_prevent_destroy
resource "azurerm_storage_container" "jobs" {
  # checkov:skip=CKV2_AZURE_21: no blob read logging, as above.
  name                  = "jobs"
  storage_account_id    = azurerm_storage_account.this.id
  container_access_type = "private"
}

# Scoped to the container: the identity has no reason to reach any other.
resource "azurerm_role_assignment" "identity_profile_contributor" {
  scope                = local.profile_container_scope
  role_definition_name = "Storage Blob Data Contributor"
  principal_id         = azurerm_user_assigned_identity.this.principal_id
  # Stated: looking up a just-created identity fails intermittently.
  principal_type = "ServicePrincipal"
}

resource "azurerm_role_assignment" "identity_jobs_contributor" {
  scope                = local.jobs_container_scope
  role_definition_name = "Storage Blob Data Contributor"
  principal_id         = azurerm_user_assigned_identity.this.principal_id
  principal_type       = "ServicePrincipal"
}

# For `make show`, run locally against the real blobs.
resource "azurerm_role_assignment" "deployer_profile_contributor" {
  for_each = toset(var.key_vault_administrator_object_ids)

  scope                = local.profile_container_scope
  role_definition_name = "Storage Blob Data Contributor"
  principal_id         = each.value
}

resource "azurerm_role_assignment" "deployer_jobs_contributor" {
  for_each = toset(var.key_vault_administrator_object_ids)

  scope                = local.jobs_container_scope
  role_definition_name = "Storage Blob Data Contributor"
  principal_id         = each.value
}
