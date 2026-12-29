resource "azurerm_container_app" "this" {
  name                         = local.names.container_app
  container_app_environment_id = data.azurerm_container_app_environment.platform.id
  resource_group_name          = data.azurerm_resource_group.this.name

  # No `location`: a container app inherits its environment's region and the
  # provider rejects the argument.

  # Single: weighted traffic would answer from whichever revision was warm.
  revision_mode = "Single"

  # Stated, or every plan proposes clearing what the API reports back.
  workload_profile_name = "Consumption"

  identity {
    type         = "UserAssigned"
    identity_ids = [azurerm_user_assigned_identity.this.id]
  }

  # `make deploy` maps it to MICROSOFT_SIGN_IN_KEY, so it must be applied before that deploy.
  secret {
    name  = local.microsoft_sign_in_key_secret
    value = random_password.microsoft_sign_in_key.result
  }

  ingress {
    # The app's sign-in stands in front of it.
    external_enabled = true
    target_port      = local.target_port
    transport        = "auto"

    traffic_weight {
      latest_revision = true
      percentage      = 100
    }
  }

  template {
    min_replicas = 0
    max_replicas = 1

    container {
      name   = "career"
      image  = local.image
      cpu    = local.container_cpu
      memory = local.container_memory

      # No `command`: the image's ENTRYPOINT names the script.
      args = ["serve"]

      dynamic "env" {
        for_each = local.common_env
        content {
          name  = env.key
          value = env.value
        }
      }

      # Microsoft sign-in's are left to `make deploy`: the placeholder has no use for them.

      # Read only by the placeholder image, so the probes find it.
      env {
        name  = "PORT"
        value = tostring(local.target_port)
      }

      # Liveness must not depend on storage, or a blob blip restarts the container.
      liveness_probe {
        transport               = "HTTP"
        port                    = local.target_port
        path                    = "/healthz"
        initial_delay           = 5
        interval_seconds        = 30
        timeout                 = 5
        failure_count_threshold = 3
      }

      readiness_probe {
        transport               = "HTTP"
        port                    = local.target_port
        path                    = "/readyz"
        interval_seconds        = 10
        timeout                 = 5
        failure_count_threshold = 3
        success_count_threshold = 1
      }
    }
  }

  tags = local.tags

  # `make deploy` owns the image and env after the first revision.
  lifecycle {
    ignore_changes = [
      template[0].container[0].image,
      template[0].container[0].env,
    ]
  }
}
