# The twice-weekly pipeline. A job, not an in-process scheduler: the app scales to zero.

resource "azurerm_container_app_job" "pipeline" {
  name                         = local.names.pipeline_job
  resource_group_name          = data.azurerm_resource_group.this.name
  container_app_environment_id = data.azurerm_container_app_environment.platform.id

  # Unlike the app, which rejects this argument: a job must state its own region.
  location = data.azurerm_container_app_environment.platform.location

  workload_profile_name = "Consumption"

  identity {
    type         = "UserAssigned"
    identity_ids = [azurerm_user_assigned_identity.this.id]
  }

  # Generous: a retry costs another round of API calls.
  replica_timeout_in_seconds = 600
  replica_retry_limit        = 1

  schedule_trigger_config {
    # 06:00 UTC Mondays and Thursdays: twice a week fits SerpApi's free 250
    # searches a month, and Thursday's run feeds Friday's digest.
    cron_expression          = "0 6 * * 1,4"
    parallelism              = 1
    replica_completion_count = 1
  }

  template {
    container {
      name   = "pipeline"
      image  = local.image
      cpu    = local.container_cpu
      memory = local.container_memory

      args = ["pipeline"]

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

  # `make deploy` owns the image and env, as for the app.
  lifecycle {
    ignore_changes = [
      template[0].container[0].image,
      template[0].container[0].env,
    ]
  }
}
