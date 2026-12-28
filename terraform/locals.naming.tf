locals {
  # Written out from the archived Azure/naming module's formula, so every name
  # is byte-identical to the one it gave.
  name_suffix = "${var.project_name}-${var.environment}"

  # The module's unique suffix: the first letter, then the main string, cut to four.
  name_unique = substr("${random_string.name_unique_first_letter.result}${random_string.name_unique.result}", 0, 4)

  names = {
    container_app          = substr("ca-${local.name_suffix}", 0, 32)
    resource_group         = substr("rg-${local.name_suffix}", 0, 90)
    user_assigned_identity = substr("uai-${local.name_suffix}", 0, 128)

    # These names are global across every tenant.
    ai_account      = substr("oai-${local.name_suffix}-${local.name_unique}", 0, 24)
    key_vault       = substr("kv-${local.name_suffix}-${local.name_unique}", 0, 24)
    storage_account = substr("st${var.project_name}${var.environment}${local.name_unique}", 0, 24)

    # The workload suffix is how the job-failure alert finds a job.
    backup_job   = substr("caj-${local.name_suffix}-backup", 0, 32)
    digest_job   = substr("caj-${local.name_suffix}-digest", 0, 32)
    pipeline_job = substr("caj-${local.name_suffix}-pipeline", 0, 32)
  }
}
