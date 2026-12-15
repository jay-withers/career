#   terraform init -backend-config=backends/dev.hcl
resource_group_name  = "rg-tfstate-shared"
storage_account_name = "sttfsharedjw2"
container_name       = "career"
key                  = "dev.terraform.tfstate"

use_oidc         = true
use_azuread_auth = true
