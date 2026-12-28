variable "project_name" {
  description = "Short name for this project, in every resource name (locals.naming.tf)."
  type        = string
  default     = "career"

  validation {
    # Lowercase, and short enough for 32-character container app names.
    condition     = can(regex("^[a-z][a-z0-9]{1,14}$", var.project_name))
    error_message = "project_name must be 2-15 lowercase alphanumerics starting with a letter."
  }
}

variable "tags" {
  description = "Tags merged over the defaults in locals.tf."
  type        = map(string)
  default     = {}
}

# --- the shared platform ------------------------------------------------------
#
# Defaults match jay-withers/azure-container-apps at its own defaults.

variable "platform_resource_group_name" {
  description = "Resource group holding the shared Container Apps environment."
  type        = string
  default     = "rg-platform-dev"
}

variable "platform_environment_name" {
  description = "Name of the shared Container Apps environment this app runs on."
  type        = string
  default     = "cae-platform-dev"
}

variable "platform_app_insights_name" {
  description = "Name of the shared Application Insights instance the app reports telemetry to."
  type        = string
  default     = "appi-platform-dev"
}

# --- sign in with Microsoft ---------------------------------------------------

variable "microsoft_client_id" {
  description = "Client ID of the Microsoft app registration, which the commands from `make microsoft-sign-in` create. Empty hides the button, leaving the passcode."
  type        = string
  default     = ""

  validation {
    condition     = var.microsoft_client_id == "" || can(regex("^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$", var.microsoft_client_id))
    error_message = "microsoft_client_id must be empty or a lower-case GUID."
  }
}

variable "microsoft_guest_object_ids" {
  description = "Entra object IDs of the people who may sign in with Microsoft besides those in `key_vault_administrator_object_ids`. Not committed: CI reads it from the TF_VAR_MICROSOFT_GUEST_OBJECT_IDS secret, set by hand on the `dev` environment, never a variable, as those are printed in public logs; a local plan needs TF_VAR_microsoft_guest_object_ids exported."
  type        = list(string)
  default     = []
  sensitive   = true

  validation {
    condition     = alltrue([for id in var.microsoft_guest_object_ids : can(regex("^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$", id))])
    error_message = "microsoft_guest_object_ids must be lower-case Entra object ID GUIDs, not email addresses."
  }
}

# --- the nightly off-Azure backup ---------------------------------------------

variable "backup_bucket" {
  description = "The R2 bucket the backup job writes to (the cloudflare repo's `jw-app-backups`). Empty turns the backup job's selfcheck checks off, and its runs fail as not configured."
  type        = string
  default     = ""
}

variable "backup_r2_endpoint" {
  description = "The bucket's S3 endpoint, `https://<account id>.eu.r2.cloudflarestorage.com` (the cloudflare repo's `backup_bucket` output). Empty leaves the backup job failing until it is set."
  type        = string
  default     = ""
}

variable "backup_age_recipient" {
  description = "The owner's age public key (`age1...`). Every backup is encrypted to it, and its private half stays offline. Empty leaves the backup job failing until it is set."
  type        = string
  default     = ""

  validation {
    condition     = var.backup_age_recipient == "" || can(regex("^age1[0-9a-z]{58}$", var.backup_age_recipient))
    error_message = "An age X25519 public key: age1 followed by 58 lowercase letters and digits."
  }
}
