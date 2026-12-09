# The archived naming module's own random strings; moved blocks keep the account's name.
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
