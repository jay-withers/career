# terraform

This project's own infrastructure: a resource group, Key Vault, storage
account (holding the career profile and the cached job listings as two JSON
blobs), an Azure OpenAI account with one small model (`main.ai.tf`, processed
in the EU only, billed per token) and identity, plus a `azurerm_container_app` (the web app) and a
`azurerm_container_app_job` (the twice-weekly fetch/match/insights pipeline). The
shared Container Apps environment it runs on lives in
`jay-withers/azure-container-apps` and is resolved by name in `data.tf`, not
by reading that repository's state.

Same shape as `jay-withers/health`/`jay-withers/finances`: a tenant of the
shared platform rather than a root module of its own, with only `dev`
deployed (`terraform/environments/dev.tfvars`) — see `data.tf`'s comment on
why a plan against an environment the platform hasn't been applied to fails
at plan time, which is also why there's no dev/stg/prd matrix here.

## Commands

```bash
make init      # terraform init, without configuring the state backend
make fmt       # terraform fmt -recursive
make validate  # terraform init + validate (no Azure credentials needed)
make plan      # terraform init + plan
make apply     # terraform init + apply
```

`make plan`/`apply` need Azure credentials (`az login`, `ARM_SUBSCRIPTION_ID`
or equivalent) with rights on the subscription — this resolves the shared
platform environment via a data source, so even a plan needs real
credentials against an already-applied platform, unlike `github-repos`'
GitHub-only side.

## Secrets

Terraform creates the Key Vault but deliberately no
`azurerm_key_vault_secret` — nobody's credentials belong in source or in state.
Run `make secrets` for the exact `az keyvault secret set` commands once the
vault exists:

- `APP-PASSCODE` — required; opens the deployed app, beside Microsoft sign-in
  (see `src/career/api/deps.py`)
- `SERPAPI-API-KEY` — optional but recommended: Google for Jobs, the only
  source on by default (Reed's, Indeed's and employers' own adverts). Free
  plan from serpapi.com, 250 searches a month, of which the app spends at
  most 200 (see `src/career/sources/google.py`)
- `REED-API-KEY` — optional, and used only when `JOB_SOURCES` lists `reed`
  (it doesn't by default); free from reed.co.uk/developers (see
  `src/career/sources/reed.py`)
- `RESEND-API-KEY` and `DIGEST-TO` — optional; the Resend API key and the
  address the Friday digest goes to (see `src/career/digest.py`). Without
  both the digest job runs and sends nothing. The address is a secret only
  to keep it out of this public repository.
- `MCP-TOKEN` — optional; the bearer token for the read-only MCP server at
  `/mcp`, which answers 404 without it (see the repo README's
  [Asking Claude about your career](../README.md#asking-claude-about-your-career)).
  The app's identity reads every secret in the vault, so it needs no grant.
- `SENTRY-DSN` — optional; where the app and the jobs send their errors, and the
  app its page timings (see the repo README's
  [Errors and slow pages in Sentry](../README.md#errors-and-slow-pages-in-sentry)). Without it nothing
  is sent. It needs no grant either.
- `R2-ACCESS-KEY-ID`, `R2-SECRET-ACCESS-KEY` and `BACKUP-AGE-DRILL-KEY` —
  required by the backup job, whose selfcheck fails the deploy without them
  (see the repo README's Backups section and `src/career/backup.py`)

Microsoft sign-in has no secret to set. Terraform generates its signing key and
holds it in state and as the container app secret `microsoft-sign-in-key`, not in
the vault, where the pipeline identity couldn't read it to plan. The repo
README's [Signing in](../README.md#signing-in) covers the rest, including who is
let in.

### Sending domain

The digest is sent from `digest@career.jaywithers.uk`, so
`career.jaywithers.uk` must be a verified domain in Resend. Its DNS records
(the `resend._domainkey` DKIM TXT, and the `send`/`rsend` CNAMEs under
`career.jaywithers.uk`) are the `career` entry in [jay-withers/cloudflare](https://github.com/jay-withers/cloudflare)'s
`resend_domains`, next to the app's own CNAME and `asuid` TXT in
`app_domains`. To re-create the domain in Resend, put the new DKIM value
there and apply that repo. None of them clash with the app's CNAME on
`career.jaywithers.uk` itself: they're all on names under it.

<!-- BEGIN_TF_DOCS -->
## Requirements

| Name | Version |
| ---- | ------- |
| <a name="requirement_terraform"></a> [terraform](#requirement\_terraform) | >= 1.9 |
| <a name="requirement_azurerm"></a> [azurerm](#requirement\_azurerm) | ~> 5.0 |
| <a name="requirement_random"></a> [random](#requirement\_random) | ~> 3.0 |

## Providers

| Name | Version |
| ---- | ------- |
| <a name="provider_azurerm"></a> [azurerm](#provider\_azurerm) | ~> 5.0 |
| <a name="provider_random"></a> [random](#provider\_random) | ~> 3.0 |

## Modules

No modules.

## Resources

| Name | Type |
| ---- | ---- |
| [azurerm_cognitive_account.this](https://registry.terraform.io/providers/hashicorp/azurerm/latest/docs/resources/cognitive_account) | resource |
| [azurerm_cognitive_deployment.guidance](https://registry.terraform.io/providers/hashicorp/azurerm/latest/docs/resources/cognitive_deployment) | resource |
| [azurerm_container_app.this](https://registry.terraform.io/providers/hashicorp/azurerm/latest/docs/resources/container_app) | resource |
| [azurerm_container_app_custom_domain.career](https://registry.terraform.io/providers/hashicorp/azurerm/latest/docs/resources/container_app_custom_domain) | resource |
| [azurerm_container_app_environment_managed_certificate.career](https://registry.terraform.io/providers/hashicorp/azurerm/latest/docs/resources/container_app_environment_managed_certificate) | resource |
| [azurerm_container_app_job.backup](https://registry.terraform.io/providers/hashicorp/azurerm/latest/docs/resources/container_app_job) | resource |
| [azurerm_container_app_job.digest](https://registry.terraform.io/providers/hashicorp/azurerm/latest/docs/resources/container_app_job) | resource |
| [azurerm_container_app_job.pipeline](https://registry.terraform.io/providers/hashicorp/azurerm/latest/docs/resources/container_app_job) | resource |
| [azurerm_key_vault.this](https://registry.terraform.io/providers/hashicorp/azurerm/latest/docs/resources/key_vault) | resource |
| [azurerm_management_lock.account](https://registry.terraform.io/providers/hashicorp/azurerm/latest/docs/resources/management_lock) | resource |
| [azurerm_management_lock.key_vault](https://registry.terraform.io/providers/hashicorp/azurerm/latest/docs/resources/management_lock) | resource |
| [azurerm_role_assignment.deployer_jobs_contributor](https://registry.terraform.io/providers/hashicorp/azurerm/latest/docs/resources/role_assignment) | resource |
| [azurerm_role_assignment.deployer_profile_contributor](https://registry.terraform.io/providers/hashicorp/azurerm/latest/docs/resources/role_assignment) | resource |
| [azurerm_role_assignment.deployer_secrets_officer](https://registry.terraform.io/providers/hashicorp/azurerm/latest/docs/resources/role_assignment) | resource |
| [azurerm_role_assignment.identity_jobs_contributor](https://registry.terraform.io/providers/hashicorp/azurerm/latest/docs/resources/role_assignment) | resource |
| [azurerm_role_assignment.identity_openai_user](https://registry.terraform.io/providers/hashicorp/azurerm/latest/docs/resources/role_assignment) | resource |
| [azurerm_role_assignment.identity_profile_contributor](https://registry.terraform.io/providers/hashicorp/azurerm/latest/docs/resources/role_assignment) | resource |
| [azurerm_role_assignment.identity_secrets_user](https://registry.terraform.io/providers/hashicorp/azurerm/latest/docs/resources/role_assignment) | resource |
| [azurerm_storage_account.this](https://registry.terraform.io/providers/hashicorp/azurerm/latest/docs/resources/storage_account) | resource |
| [azurerm_storage_container.jobs](https://registry.terraform.io/providers/hashicorp/azurerm/latest/docs/resources/storage_container) | resource |
| [azurerm_storage_container.profile](https://registry.terraform.io/providers/hashicorp/azurerm/latest/docs/resources/storage_container) | resource |
| [azurerm_user_assigned_identity.this](https://registry.terraform.io/providers/hashicorp/azurerm/latest/docs/resources/user_assigned_identity) | resource |
| [random_password.microsoft_sign_in_key](https://registry.terraform.io/providers/hashicorp/random/latest/docs/resources/password) | resource |
| [random_string.name_unique](https://registry.terraform.io/providers/hashicorp/random/latest/docs/resources/string) | resource |
| [random_string.name_unique_first_letter](https://registry.terraform.io/providers/hashicorp/random/latest/docs/resources/string) | resource |
| [azurerm_application_insights.platform](https://registry.terraform.io/providers/hashicorp/azurerm/latest/docs/data-sources/application_insights) | data source |
| [azurerm_client_config.current](https://registry.terraform.io/providers/hashicorp/azurerm/latest/docs/data-sources/client_config) | data source |
| [azurerm_container_app_environment.platform](https://registry.terraform.io/providers/hashicorp/azurerm/latest/docs/data-sources/container_app_environment) | data source |
| [azurerm_resource_group.this](https://registry.terraform.io/providers/hashicorp/azurerm/latest/docs/data-sources/resource_group) | data source |

## Inputs

| Name | Description | Type | Default | Required |
| ---- | ----------- | ---- | ------- | :------: |
| <a name="input_backup_age_recipient"></a> [backup\_age\_recipient](#input\_backup\_age\_recipient) | The owner's age public key (`age1...`). Every backup is encrypted to it, and its private half stays offline. Empty leaves the backup job failing until it is set. | `string` | `""` | no |
| <a name="input_backup_bucket"></a> [backup\_bucket](#input\_backup\_bucket) | The R2 bucket the backup job writes to (the cloudflare repo's `jw-app-backups`). Empty turns the backup job's selfcheck checks off, and its runs fail as not configured. | `string` | `""` | no |
| <a name="input_backup_r2_endpoint"></a> [backup\_r2\_endpoint](#input\_backup\_r2\_endpoint) | The bucket's S3 endpoint, `https://<account id>.eu.r2.cloudflarestorage.com` (the cloudflare repo's `backup_bucket` output). Empty leaves the backup job failing until it is set. | `string` | `""` | no |
| <a name="input_environment"></a> [environment](#input\_environment) | Deployment environment. Drives resource naming, and selects which shared platform environment this project deploys onto. | `string` | n/a | yes |
| <a name="input_key_vault_administrator_object_ids"></a> [key\_vault\_administrator\_object\_ids](#input\_key\_vault\_administrator\_object\_ids) | Entra object IDs granted Key Vault Secrets Officer and Storage Blob Data Contributor. Listed explicitly rather than taken from whoever runs `terraform apply`, because cd-terraform applies as the pipeline identity. Not committed: CI reads it from the TF\_VAR\_KEY\_VAULT\_ADMINISTRATOR\_OBJECT\_IDS secret github-repos sets on the `dev` environment; a local plan needs TF\_VAR\_key\_vault\_administrator\_object\_ids exported. | `list(string)` | n/a | yes |
| <a name="input_microsoft_client_id"></a> [microsoft\_client\_id](#input\_microsoft\_client\_id) | Client ID of the Microsoft app registration, which the commands from `make microsoft-sign-in` create. Empty hides the button, leaving the passcode. | `string` | `""` | no |
| <a name="input_microsoft_guest_object_ids"></a> [microsoft\_guest\_object\_ids](#input\_microsoft\_guest\_object\_ids) | Entra object IDs of the people who may sign in with Microsoft besides those in `key_vault_administrator_object_ids`. Not committed: CI reads it from the TF\_VAR\_MICROSOFT\_GUEST\_OBJECT\_IDS secret, set by hand on the `dev` environment, never a variable, as those are printed in public logs; a local plan needs TF\_VAR\_microsoft\_guest\_object\_ids exported. | `list(string)` | `[]` | no |
| <a name="input_platform_app_insights_name"></a> [platform\_app\_insights\_name](#input\_platform\_app\_insights\_name) | Name of the shared Application Insights instance the app reports telemetry to. | `string` | `"appi-platform-dev"` | no |
| <a name="input_platform_environment_name"></a> [platform\_environment\_name](#input\_platform\_environment\_name) | Name of the shared Container Apps environment this app runs on. | `string` | `"cae-platform-dev"` | no |
| <a name="input_platform_resource_group_name"></a> [platform\_resource\_group\_name](#input\_platform\_resource\_group\_name) | Resource group holding the shared Container Apps environment. | `string` | `"rg-platform-dev"` | no |
| <a name="input_project_name"></a> [project\_name](#input\_project\_name) | Short name for this project, in every resource name (locals.naming.tf). | `string` | `"career"` | no |
| <a name="input_tags"></a> [tags](#input\_tags) | Tags merged over the defaults in locals.tf. | `map(string)` | `{}` | no |

## Outputs

| Name | Description |
| ---- | ----------- |
| <a name="output_ai_endpoint"></a> [ai\_endpoint](#output\_ai\_endpoint) | Endpoint of the Azure OpenAI account, for `make deploy` to set on the app and the pipeline and digest jobs. |
| <a name="output_app_url"></a> [app\_url](#output\_app\_url) | The application's stable HTTPS URL. Bookmark this one; it survives deploys. |
| <a name="output_backup_age_recipient"></a> [backup\_age\_recipient](#output\_backup\_age\_recipient) | The owner's age public key, which `make deploy` sets on the backup job. |
| <a name="output_backup_bucket"></a> [backup\_bucket](#output\_backup\_bucket) | The backup job's R2 bucket, which `make deploy` sets on it alongside the image. |
| <a name="output_backup_job_name"></a> [backup\_job\_name](#output\_backup\_job\_name) | Name of the nightly backup job, for `make deploy` and for starting a run by hand with `az containerapp job start`. |
| <a name="output_backup_r2_endpoint"></a> [backup\_r2\_endpoint](#output\_backup\_r2\_endpoint) | The backup bucket's S3 endpoint, which `make deploy` sets on the backup job. |
| <a name="output_container_app_job_name"></a> [container\_app\_job\_name](#output\_container\_app\_job\_name) | Name of the daily pipeline job, which `make deploy` passes to `az containerapp job update`. |
| <a name="output_container_app_name"></a> [container\_app\_name](#output\_container\_app\_name) | Name of the container app, which `make deploy` passes to `az containerapp update`. |
| <a name="output_digest_job_name"></a> [digest\_job\_name](#output\_digest\_job\_name) | Name of the weekly digest job, which `make deploy` also passes to `az containerapp job update`. |
| <a name="output_identity_client_id"></a> [identity\_client\_id](#output\_identity\_client\_id) | Client ID of the workload identity, which the container receives as `AZURE_CLIENT_ID` and uses to reach Key Vault and both blob containers. |
| <a name="output_identity_principal_id"></a> [identity\_principal\_id](#output\_identity\_principal\_id) | Principal ID of the workload identity, which the Microsoft app registration trusts (`make microsoft-sign-in`). |
| <a name="output_jobs_container_url"></a> [jobs\_container\_url](#output\_jobs\_container\_url) | Blob container holding the cached job listings, market insights and advancement guidance. |
| <a name="output_key_vault_name"></a> [key\_vault\_name](#output\_key\_vault\_name) | Key Vault name, for populating secrets with `az keyvault secret set`. |
| <a name="output_microsoft_allowed_object_ids"></a> [microsoft\_allowed\_object\_ids](#output\_microsoft\_allowed\_object\_ids) | Who may sign in with Microsoft, which `make deploy` sets on the app. Sensitive, to stay out of a public PR's plan. |
| <a name="output_microsoft_client_id"></a> [microsoft\_client\_id](#output\_microsoft\_client\_id) | Client ID of the Microsoft app registration, which `make deploy` sets on the app. Empty while signing in with Microsoft is off. |
| <a name="output_microsoft_sign_in_key_secret"></a> [microsoft\_sign\_in\_key\_secret](#output\_microsoft\_sign\_in\_key\_secret) | Name of the container app secret `make deploy` maps to `MICROSOFT_SIGN_IN_KEY`. Missing until the secret exists. |
| <a name="output_microsoft_tenant_id"></a> [microsoft\_tenant\_id](#output\_microsoft\_tenant\_id) | The Entra tenant people sign in to, which `make deploy` sets on the app. |
| <a name="output_profile_container_url"></a> [profile\_container\_url](#output\_profile\_container\_url) | Blob container holding the career profile, for `make deploy` and for `make show` run locally. |
| <a name="output_resource_group_name"></a> [resource\_group\_name](#output\_resource\_group\_name) | This project's resource group. |
<!-- END_TF_DOCS -->
