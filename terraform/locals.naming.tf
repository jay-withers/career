locals {
  # Resource names, written out rather than taken from the archived
  # Azure/naming/azurerm registry module. Each is that module's formula
  # (0.4.4, no prefix): `<abbreviation>-<project>-<environment>[-<workload>]`,
  # cut to the resource's length limit, so every name is byte-identical to the
  # one the module gave. Both parts are validated non-empty and lowercase, so
  # nothing needs the module's `compact` or `lower`.
  name_suffix = "${var.project_name}-${var.environment}"

  # The storage account's unique suffix, as the module built it (default
  # unique-length 4, no unique-seed): the first letter, then the main string,
  # cut to four characters. The strings are in main.naming.tf.
  name_unique = substr("${random_string.name_unique_first_letter.result}${random_string.name_unique.result}", 0, 4)

  names = {
    container_app          = substr("ca-${local.name_suffix}", 0, 32)
    key_vault              = substr("kv-${local.name_suffix}", 0, 24)
    resource_group         = substr("rg-${local.name_suffix}", 0, 90)
    user_assigned_identity = substr("uai-${local.name_suffix}", 0, 128)

    # A storage account name is global across every Azure tenant, and
    # "stcareerdev" was already taken by an unrelated customer, hence the
    # unique suffix.
    storage_account = substr("st${var.project_name}${var.environment}${local.name_unique}", 0, 24)

    # A job's name carries its workload, to match the platform's job-failure
    # alert convention (caj-<project>-<env>-<workload>).
    backup_job   = substr("caj-${local.name_suffix}-backup", 0, 32)
    digest_job   = substr("caj-${local.name_suffix}-digest", 0, 32)
    pipeline_job = substr("caj-${local.name_suffix}-pipeline", 0, 32)
  }
}
