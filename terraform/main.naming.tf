# The random strings behind the storage account's unique name suffix
# (locals.naming.tf). They were the archived Azure/naming module's own, with
# the same arguments (numeric is the module's unique-include-numbers default);
# the moved blocks keep their stored values, so the account keeps its name.
resource "random_string" "name_unique" {
  length  = 60
  special = false
  upper   = false
  numeric = true
}

resource "random_string" "name_unique_first_letter" {
  length  = 1
  special = false
  upper   = false
  numeric = false
}

moved {
  from = module.naming.random_string.main
  to   = random_string.name_unique
}

moved {
  from = module.naming.random_string.first_letter
  to   = random_string.name_unique_first_letter
}
