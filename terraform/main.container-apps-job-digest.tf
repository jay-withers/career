# The weekly digest email, from the job cache the pipeline already wrote.

resource "azurerm_container_app_job" "digest" {
  name                         = local.names.digest_job
  resource_group_name          = data.azurerm_resource_group.this.name
  container_app_environment_id = data.azurerm_container_app_environment.platform.id

  # A job must state its own region.
  location = data.azurerm_container_app_environment.platform.location

  workload_profile_name = "Consumption"

  identity {
    type         = "UserAssigned"
    identity_ids = [azurerm_user_assigned_identity.this.id]
  }

  # A retry is safe: the per-week idempotency key stops a second send.
  replica_timeout_in_seconds = 300
  replica_retry_limit        = 1

  schedule_trigger_config {
    # Fridays 19:00 UTC: cron has no time zone, so early evening either way.
    cron_expression          = "0 19 * * 5"
    parallelism              = 1
    replica_completion_count = 1
  }

  template {
    container {
      name   = "digest"
      image  = local.image
      cpu    = local.container_cpu
      memory = local.container_memory

      args = ["digest"]

      dynamic "env" {
        for_each = local.common_env
        content {
          name  = env.key
          value = env.value
        }
      }
    }
  }

  tags = local.tags

  lifecycle {
    ignore_changes = [
      template[0].container[0].image,
      template[0].container[0].env,
    ]
  }
}
