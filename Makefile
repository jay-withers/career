TF_DIR := terraform
ENV ?= dev

IMAGE_REGISTRY ?= ghcr.io/jay-withers/career
IMAGE_TAG ?= $(shell git rev-parse --short HEAD)
# `file` means the ?= default fired rather than the caller passing one.
IMAGE_TAG_EXPLICIT := $(filter-out file,$(origin IMAGE_TAG))

.DEFAULT_GOAL := help

.PHONY: help install lint test e2e typecheck run seed import show pipeline pipeline-local digest-preview build push deploy deployed-tag smoke url logs secrets microsoft-sign-in init fmt validate plan apply

help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) \
		| awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-18s\033[0m %s\n", $$1, $$2}'

install: ## Install mise tools, pre-commit hooks and Python dependencies
	mise install
	pre-commit install
	pre-commit install --hook-type commit-msg
	uv sync --extra dev

test: ## Run the test suite
	uv run --extra dev pytest

# `--with-deps` is left to CI: it needs root for apt.
e2e: ## Install Playwright's Chromium and run the browser tests in tests/e2e/
	uv run --extra dev playwright install chromium
	uv run --extra dev pytest tests/e2e

typecheck: ## Type-check src/ and tests/ with mypy (config in pyproject.toml)
	uv run --extra dev mypy

lint: ## Run every pre-commit hook against every file
	pre-commit run --all-files

# No Azure: each document falls back to a local file.
# This machine only (BIND= changes it): that passcode is public, and a restored profile is
# the real one. The URLs are cleared so an edit here never reaches the live one.
run: ## Serve locally on PORT (default 8000) against local files
	PROFILE_CONTAINER_URL= JOBS_CONTAINER_URL= APP_PASSCODE=$${APP_PASSCODE:-local} uv run career serve --reload --host "$(or $(BIND),127.0.0.1)" --port "$(or $(PORT),8000)"

seed: ## Write synthetic profile/job data to the local files (pass FORCE=1 to overwrite)
	PROFILE_CONTAINER_URL= JOBS_CONTAINER_URL= uv run career seed $(if $(FORCE),--force)

# Asks for the owner's age key, so it is never on a command line. Then `make run`.
restore-local: ## Decrypt a downloaded backup into the local profile (FILE=profile.json.age, FORCE=1 to replace)
	@if [ -z "$(FILE)" ]; then echo "error: pass FILE=/path/to/profile.json.age" >&2; exit 1; fi
	PROFILE_CONTAINER_URL= JOBS_CONTAINER_URL= uv run career restore "$(FILE)" $(if $(FORCE),--force)

# Against the real blobs: needs Storage Blob Data Contributor on both containers.
show: ## Print the deployed profile and job cache as JSON
	PROFILE_CONTAINER_URL="$$(terraform -chdir=$(TF_DIR) output -raw profile_container_url)" \
	JOBS_CONTAINER_URL="$$(terraform -chdir=$(TF_DIR) output -raw jobs_container_url)" \
		uv run career show

pipeline: ## Run the fetch/match/insights pipeline against the real blobs
	PROFILE_CONTAINER_URL="$$(terraform -chdir=$(TF_DIR) output -raw profile_container_url)" \
	JOBS_CONTAINER_URL="$$(terraform -chdir=$(TF_DIR) output -raw jobs_container_url)" \
		uv run career pipeline

pipeline-local: ## Run the pipeline against local files only
	PROFILE_CONTAINER_URL= JOBS_CONTAINER_URL= uv run career pipeline

digest-preview: ## Render the weekly email from local files into .digest-preview/, without sending
	PROFILE_CONTAINER_URL= JOBS_CONTAINER_URL= uv run career digest --preview .digest-preview

# Container Apps runs amd64 only; an arm64 image crash-loops with exec format error.
build: ## Build the image for linux/amd64 (set IMAGE_TAG, defaults to the git SHA)
	docker buildx build --platform linux/amd64 --load \
		-t $(IMAGE_REGISTRY)/career:$(IMAGE_TAG) .

push: ## Push the image to ghcr.io (needs write:packages)
	gh auth token | docker login ghcr.io -u $$(gh api user --jq .login) --password-stdin
	docker push $(IMAGE_REGISTRY)/career:$(IMAGE_TAG)

# No default tag: the local SHA may never have been pushed.
deploy: ## Roll an image tag onto the app and every job (IMAGE_TAG required)
	@if [ -z "$(IMAGE_TAG_EXPLICIT)" ]; then \
		echo "error: pass a tag explicitly, e.g. make deploy IMAGE_TAG=v0.1.0" >&2; exit 1; fi
	@case "$(IMAGE_TAG)" in latest|main|unset) \
		echo "error: $(IMAGE_TAG) is a moving tag. Container Apps only creates a revision when the template changes, so re-pushing one deploys nothing and reports success." >&2; exit 1;; esac
	terraform -chdir=$(TF_DIR) init -reconfigure -backend-config=backends/$(ENV).hcl
	@# Read first: a failed read among az's arguments would blank a good value. Only
	@# microsoft_client_id may be empty, which turns Microsoft sign-in off. az prints
	@# nothing, as it would repeat the object IDs into a public log.
	@set -eu; \
	out() { v="$$(terraform -chdir=$(TF_DIR) output -raw "$$1")" && { [ -n "$$v" ] || [ "$$1" = microsoft_client_id ]; } \
		|| { echo "error: can't read $$1 from Terraform, so nothing was deployed: run cd-terraform first" >&2; exit 1; }; \
		printf '%s' "$$v"; }; \
	app="$$(out container_app_name)"; \
	rg="$$(out resource_group_name)"; \
	profile="$$(out profile_container_url)"; \
	jobs="$$(out jobs_container_url)"; \
	app_url="$$(out app_url)"; \
	ms_client="$$(out microsoft_client_id)"; \
	ms_tenant="$$(out microsoft_tenant_id)"; \
	ms_allowed="$$(out microsoft_allowed_object_ids)"; \
	ms_key="$$(out microsoft_sign_in_key_secret)"; \
	ai_endpoint="$$(out ai_endpoint)"; \
	echo "updating $$app to $(IMAGE_TAG)"; \
	az containerapp update --name "$$app" --resource-group "$$rg" --output none \
		--image $(IMAGE_REGISTRY)/career:$(IMAGE_TAG) \
		--set-env-vars IMAGE_TAG=$(IMAGE_TAG) \
		PROFILE_CONTAINER_URL="$$profile" \
		JOBS_CONTAINER_URL="$$jobs" \
		APP_URL="$$app_url" \
		MICROSOFT_CLIENT_ID="$$ms_client" \
		MICROSOFT_TENANT_ID="$$ms_tenant" \
		MICROSOFT_ALLOWED_OBJECT_IDS="$$ms_allowed" \
		MICROSOFT_SIGN_IN_KEY="secretref:$$ms_key" \
		AI_ENDPOINT="$$ai_endpoint"; \
	for job in container_app_job_name digest_job_name; do \
		az containerapp job update \
			--name "$$(terraform -chdir=$(TF_DIR) output -raw $$job)" \
			--resource-group "$$(terraform -chdir=$(TF_DIR) output -raw resource_group_name)" \
			--image $(IMAGE_REGISTRY)/career:$(IMAGE_TAG) \
			--set-env-vars IMAGE_TAG=$(IMAGE_TAG) \
			PROFILE_CONTAINER_URL="$$(terraform -chdir=$(TF_DIR) output -raw profile_container_url)" \
			JOBS_CONTAINER_URL="$$(terraform -chdir=$(TF_DIR) output -raw jobs_container_url)" \
			AI_ENDPOINT="$$ai_endpoint" \
			|| exit 1; \
	done
	az containerapp job update \
		--name "$$(terraform -chdir=$(TF_DIR) output -raw backup_job_name)" \
		--resource-group "$$(terraform -chdir=$(TF_DIR) output -raw resource_group_name)" \
		--image $(IMAGE_REGISTRY)/career:$(IMAGE_TAG) \
		--set-env-vars IMAGE_TAG=$(IMAGE_TAG) \
		PROFILE_CONTAINER_URL="$$(terraform -chdir=$(TF_DIR) output -raw profile_container_url)" \
		JOBS_CONTAINER_URL="$$(terraform -chdir=$(TF_DIR) output -raw jobs_container_url)" \
		BACKUP_BUCKET="$$(terraform -chdir=$(TF_DIR) output -raw backup_bucket)" \
		BACKUP_R2_ENDPOINT="$$(terraform -chdir=$(TF_DIR) output -raw backup_r2_endpoint)" \
		BACKUP_AGE_RECIPIENT="$$(terraform -chdir=$(TF_DIR) output -raw backup_age_recipient)"

# Empty while the app still runs Terraform's placeholder image.
deployed-tag: ## Print the image tag live on the app
	@terraform -chdir=$(TF_DIR) init -reconfigure -backend-config=backends/$(ENV).hcl >/dev/null
	@az containerapp show \
		--name "$$(terraform -chdir=$(TF_DIR) output -raw container_app_name)" \
		--resource-group "$$(terraform -chdir=$(TF_DIR) output -raw resource_group_name)" \
		--query 'properties.template.containers[0].image' -o tsv \
		| sed -n 's|^$(IMAGE_REGISTRY)/career:||p'

# The shared smoke.sh, at the commit cd-publish pins the deploy workflow to.
WORKFLOWS_SHA = $(shell sed -n 's|.*container-apps-deploy\.yml@\([0-9a-f]\{40\}\).*|\1|p' .github/workflows/cd-publish.yml | head -n 1)
SMOKE_SH_URL = https://raw.githubusercontent.com/jay-withers/workflows/$(WORKFLOWS_SHA)/scripts/smoke.sh

smoke: ## Check IMAGE_TAG is live and ready on the app, and selfcheck every job (IMAGE_TAG required)
	@if [ -z "$(IMAGE_TAG_EXPLICIT)" ]; then \
		echo "error: pass the tag to check, e.g. make smoke IMAGE_TAG=v0.1.0" >&2; exit 1; fi
	@terraform -chdir=$(TF_DIR) init -reconfigure -backend-config=backends/$(ENV).hcl >/dev/null
	@[ -n "$(WORKFLOWS_SHA)" ] || { echo "smoke: no container-apps-deploy.yml@<sha> pin in .github/workflows/cd-publish.yml" >&2; exit 1; }
	@script="$$(mktemp)"; trap 'rm -f "$$script"' EXIT; \
	curl -fsSL --retry 3 -o "$$script" "$(SMOKE_SH_URL)" || { echo "smoke: can't fetch $(SMOKE_SH_URL)" >&2; exit 1; }; \
	bash "$$script" $(IMAGE_TAG) \
		"$$(terraform -chdir=$(TF_DIR) output -raw resource_group_name)" \
		$(IMAGE_REGISTRY)/career \
		app:"$$(terraform -chdir=$(TF_DIR) output -raw container_app_name)" \
		job:"$$(terraform -chdir=$(TF_DIR) output -raw container_app_job_name)" \
		job:"$$(terraform -chdir=$(TF_DIR) output -raw digest_job_name)" \
		job:"$$(terraform -chdir=$(TF_DIR) output -raw backup_job_name)"

url: ## Print the application's URL
	@terraform -chdir=$(TF_DIR) output -raw app_url; echo

logs: ## Tail the deployed app's logs
	az containerapp logs show \
		--name "$$(terraform -chdir=$(TF_DIR) output -raw container_app_name)" \
		--resource-group "$$(terraform -chdir=$(TF_DIR) output -raw resource_group_name)" \
		--container career --follow

secrets: ## Print the az commands that populate this project's Key Vault
	@echo "az keyvault secret set --vault-name $$(terraform -chdir=$(TF_DIR) output -raw key_vault_name) --name APP-PASSCODE --value <passcode>"
	@echo "az keyvault secret set --vault-name $$(terraform -chdir=$(TF_DIR) output -raw key_vault_name) --name SERPAPI-API-KEY --value <serpapi-api-key>"
	@echo "az keyvault secret set --vault-name $$(terraform -chdir=$(TF_DIR) output -raw key_vault_name) --name REED-API-KEY --value <reed-api-key>"
	@echo "az keyvault secret set --vault-name $$(terraform -chdir=$(TF_DIR) output -raw key_vault_name) --name RESEND-API-KEY --value <resend-api-key>"
	@echo "az keyvault secret set --vault-name $$(terraform -chdir=$(TF_DIR) output -raw key_vault_name) --name DIGEST-TO --value <your-email-address>"
	@echo "printf %s \"\$$(cat)\" | az keyvault secret set --vault-name $$(terraform -chdir=$(TF_DIR) output -raw key_vault_name) --name MCP-TOKEN --file /dev/stdin -o none"
	@echo "printf %s \"\$$(cat)\" | az keyvault secret set --vault-name $$(terraform -chdir=$(TF_DIR) output -raw key_vault_name) --name SENTRY-DSN --file /dev/stdin -o none"
	@echo "az keyvault secret set --vault-name $$(terraform -chdir=$(TF_DIR) output -raw key_vault_name) --name R2-ACCESS-KEY-ID --value <r2-access-key-id>"
	@echo "az keyvault secret set --vault-name $$(terraform -chdir=$(TF_DIR) output -raw key_vault_name) --name R2-SECRET-ACCESS-KEY --value <r2-secret-access-key>"
	@echo "uv run python -c 'from pyrage import x25519; print(x25519.Identity.generate())' | az keyvault secret set --vault-name $$(terraform -chdir=$(TF_DIR) output -raw key_vault_name) --name BACKUP-AGE-DRILL-KEY --file /dev/stdin -o none"

microsoft-sign-in: ## Print the az commands that set up Microsoft sign-in, for the owner to run once
	@terraform -chdir=$(TF_DIR) init -reconfigure -backend-config=backends/$(ENV).hcl >/dev/null
	@tenant="$$(terraform -chdir=$(TF_DIR) output -raw microsoft_tenant_id)" && \
	principal="$$(terraform -chdir=$(TF_DIR) output -raw identity_principal_id)" && \
	url="$$(terraform -chdir=$(TF_DIR) output -raw app_url)" && \
	scripts/microsoft-sign-in.sh "$$tenant" "$$principal" "$$url"

init: ## terraform init, without configuring the state backend
	terraform -chdir=$(TF_DIR) init -backend=false

fmt: ## terraform fmt -recursive
	terraform -chdir=$(TF_DIR) fmt -recursive

validate: init ## terraform init + validate (no Azure credentials needed)
	terraform -chdir=$(TF_DIR) validate

plan: ## terraform init + plan
	terraform -chdir=$(TF_DIR) init -reconfigure -backend-config=backends/$(ENV).hcl
	terraform -chdir=$(TF_DIR) plan -var-file=environments/$(ENV).tfvars

apply: ## terraform init + apply
	terraform -chdir=$(TF_DIR) init -reconfigure -backend-config=backends/$(ENV).hcl
	terraform -chdir=$(TF_DIR) apply -var-file=environments/$(ENV).tfvars
