# career

A personal web app: career profile storage (roles, experience,
certifications), job-opportunity
aggregation from a handful of job-board APIs, and market/advancement
insights derived from what that aggregation collects.

Runs as a single-user tool on `jay-withers/azure-container-apps`' shared
Container Apps environment, the same shape as `jay-withers/health` and
`jay-withers/finances` — see `terraform/README.md` for the infrastructure
and `CLAUDE.md` for the full design reasoning.

## What it does

- **Profile**: roles, certifications and the skills derived from them,
  edited through the app's own UI, plus job preferences (work mode, permanent or
  contract, salary, how far from home) that the matching respects. Saving
  preferences or skills re-scores the cached jobs straight away.
- **Jobs**: a pipeline (`career pipeline`, run as a scheduled Container
  Apps Job at 06:00 UTC on Mondays and Thursdays) fetches listings from
  Google for Jobs through SerpApi, which covers Indeed, Reed, LinkedIn and
  employers' own careers sites,
  scores each one against the stored profile, and caches the result for
  review at `/jobs`, where each can be marked reviewed, applied or dismissed,
  with an undo. A "refresh now" button runs the same pipeline
  on demand, and shows beside it when the pipeline last ran (in UTC).
  Each run spends up to two SerpApi searches per desired title, and the
  app stops at 200 a month, inside SerpApi's free 250.
- **Insights**: `/insights` shows which of the profile's own skills are
  most in-demand across the cached listings, the most common titles seen,
  and advancement guidance (skill gaps and plausible next roles) written by
  a small Azure OpenAI model in the app's own subscription.
- **Weekly digest**: every Friday at 19:00 UTC, a second job
  (`career digest`) emails the week's new matches through Resend. It reads
  the cache the pipeline wrote and fetches nothing. Without `RESEND-API-KEY`
  and `DIGEST-TO` in Key Vault it skips the send.
- **Signing in**: with Microsoft or a shared passcode (see
  [Signing in](#signing-in)).
- **Asking Claude**: `/mcp` lets a Claude app read the profile, the jobs and the
  insights, and change nothing (see
  [Asking Claude about your career](#asking-claude-about-your-career)).

It's served at `career.jaywithers.uk`, an Azure-managed certificate on a
custom domain whose DNS records live in
[jay-withers/cloudflare](https://github.com/jay-withers/cloudflare).

## Getting started

Once per machine, set up the tools with
[jay-withers/toolchain](https://github.com/jay-withers/toolchain)
(`bash src/setup.sh`), which installs [mise](https://mise.jdx.dev). Then, in
this repo:

```bash
mise trust && make install   # make install runs `mise install` first
```

`mise.toml` pins every tool this repo's hooks, build and CI use; CI installs
the same versions (jay-withers/workflows v1.26.1+). Add a tool there rather
than installing it by hand.

`make install` also syncs the Python dependencies with uv.

Then, with no Azure involved at all:

```bash
make run              # serve on :8000 (PORT=8001 for another) against a local profile/jobs file
make pipeline-local    # run the fetch/match/insights pipeline locally
```

`make run` reads `APP_PASSCODE` from the environment (default `local` if
unset) and falls back to `.career-profile.json`/`.career-jobs.json` in the
working directory when `PROFILE_CONTAINER_URL`/`JOBS_CONTAINER_URL` aren't
set — see `.env.example`. It shows only the passcode: Microsoft sign-in needs
the deployed app's managed identity, so it can't finish on a laptop.

The advancement guidance is skipped unless `AI_ENDPOINT` is set. To try it
locally, run `az login`, set `AI_ENDPOINT` in `.env` to what
`terraform -chdir=terraform output -raw ai_endpoint` prints, and run
`make pipeline-local`. There is no API key: your account needs the
**Cognitive Services OpenAI User** role on the Azure OpenAI account, which
Terraform gives only to the app. With `AZURE_KEYVAULT_TOKEN` set the step is
skipped too, since that token only opens Key Vault.

A fresh checkout's local profile and job cache are both empty. Run
`make seed` to fill them with an invented Senior Platform Engineer profile
and a matching set of scored job listings, so the review queue, insights
and advancement pages all have something to show. It refuses to touch a
local profile that already has data (pass `make seed FORCE=1` to overwrite
it) and refuses outright if `PROFILE_CONTAINER_URL`/`JOBS_CONTAINER_URL` are
set, so it can never overwrite the real deployed data.

## Commands

Run `make` (or `make help`) to list every target. The ones worth knowing:

```bash
make test        # run the test suite (pytest)
make typecheck   # mypy; CI runs it too
make e2e         # installs Chromium, then the browser tests in tests/e2e/
make lint         # run every pre-commit hook against every file
make run          # serve locally against local files
make seed         # write synthetic profile/job data to the local files
make pipeline-local  # run the pipeline locally
make digest-preview  # render the weekly email from local files into .digest-preview/, sending nothing
make show         # print the deployed profile and job cache as JSON
make pipeline     # run the pipeline against the real blobs
make url          # the deployed app's URL
make microsoft-sign-in  # print the az commands that set up Microsoft sign-in
make logs         # tail the deployed app's logs
make build        # build the container image (linux/amd64)
make push         # push it to ghcr.io (needs write:packages)
make deploy IMAGE_TAG=vX.Y.Z  # roll a published tag onto the app, the pipeline job and the digest job
```

`terraform/README.md` has the Terraform-side commands (`init`/`fmt`/
`validate`/`plan`/`apply`) and the `az keyvault secret set` calls
(`make secrets`) needed before the deployed app or pipeline job can start.

**Releases deploy themselves**, except one with a major dependency update, or
while Terraform is waiting to be applied or failed: those open a
`deploy-pending` issue and wait for `cd-publish` to be run with the tag. When a
merge publishes a new image,
`cd-publish`'s `deploy` job runs this same `make deploy IMAGE_TAG=<release>`
against dev, through the shared `container-apps-deploy.yml` (OIDC in the `dev`
GitHub environment). To redeploy an existing tag — after a failed deploy, or an
apply that recreated a workload — run `cd-publish` from the Actions tab with
that tag. Running `make deploy` by hand is for anything else, such as a
rollback.

**Every deploy is smoke-tested, and a failed one rolls back.** Before deploying,
the workflow records `make deployed-tag` (the tag on the app now). After it,
`make smoke` (jay-withers/workflows' `scripts/smoke.sh`, fetched at the commit
cd-publish pins) checks that the app and every job are configured with
the new tag, that the app's `/healthz` reports it as `version` on its default
FQDN (allowing five minutes for a cold start), and that `/readyz` answers 200.
It then starts one run of each job with its args swapped for `career selfcheck`,
which checks the settings, secrets and storage a real run needs and does
nothing else, and waits for each to succeed.
If the deploy or the smoke test fails, the workflow redeploys the recorded tag,
smoke-tests that, and fails the run, so a `deploy-failed` issue says whether
dev is back on the old version. Rolling back moves the image only: a release
must not change stored data in a way the previous version can't read.

## Backups

The profile is one blob in one LRS storage account. Versioning, soft delete and
`prevent_destroy` cover a bad write or a slip of the hand, but not losing the
subscription. So the **backup job** (`career backup`, 03:00 UTC daily) copies
`profile.json` to the cloudflare repo's R2 bucket `jw-app-backups`, encrypted
with [age](https://age-encryption.org). It works the same way as health's and
finances':

- `daily/career/<UTC timestamp>/profile.json.age`, kept 30 days.
- `monthly/career/<yyyy-mm>/profile.json.age`, written by the first run in the
  month whose daily copy verifies, kept a year.

Only the profile: the job cache (`jobs.json`) is rebuilt from the job boards
by every pipeline run. Nothing is overwritten: a rerun adds a copy beside the
earlier ones.

Each copy is encrypted to two keys. One is **the owner's**, whose public half
is `backup_age_recipient` in `terraform/environments/dev.tfvars` (the same key
as the other apps') and whose private half is kept offline. The other is a
**drill key** in Key Vault (`BACKUP-AGE-DRILL-KEY`). After every upload the job
downloads the copy, decrypts it with the drill key, checks it matches byte for
byte and parses it as a `Profile`. Any failure fails the job, which
obsview shows as a failed run and the daily estate check reports.

**Setup (once):** put the R2 token's two halves (an Account API token with
**Object Read & Write** on `jw-app-backups` only; the other apps' works) in Key
Vault as `R2-ACCESS-KEY-ID` and `R2-SECRET-ACCESS-KEY`, and generate the drill
key straight into Key Vault. `make secrets` prints all three commands. Do it
**before** a release with the backup job deploys: the job's selfcheck checks
them, so a missing one fails the smoke test and rolls the release back.

**Restoring.** Download the newest `profile.json.age` from `daily/career/<UTC timestamp>/` in the R2 bucket
`jw-app-backups` (Cloudflare dashboard). In a checkout of this repo that has had `make install`,
run this and paste the key from your password manager when asked:

```bash
make restore-local FILE=~/Downloads/profile.json.age
make run
```

`FORCE=1` replaces a local profile that's already there. It checks the file first and writes
nothing if it's bad, and the key is never saved or shown. This needs no cloud. What you
change then stays on the laptop.

Only the profile comes back: any local job list stays as it was until you refresh it.

To put it back, first check the live profile (`make show`) for anything newer than the
backup, as this replaces the whole profile. Then upload the file the restore named
(`.career-profile.json` unless `LOCAL_PROFILE_PATH` says otherwise) as `profile.json`
with `az storage blob upload --auth-mode login --overwrite` into the `profile` container (after a
rebuild, the new account's), and delete the local file: it is your real profile, unencrypted.

## Signing in

The passcode always works. **Sign in with Microsoft** appears above it once it
is set up, and lets in only the people you list. Either way the session lasts 30
days.

To set it up, once, after the Terraform that adds the signing key is live:

1. Run `make microsoft-sign-in`. It prints `az` commands and runs none of them.
   They create an app registration for this tenant only, let you in, consent for
   everyone it lets in, and trust the app's managed identity, so there is no
   client secret to keep or renew.
2. Run them in a shell signed in to Azure as yourself. The last one prints a
   `microsoft_client_id` line.
3. Add that line to `terraform/environments/dev.tfvars` and merge it.
4. Once cd-terraform has finished successfully, run cd-publish with the live
   release's tag (`make deployed-tag`). A Terraform change alone doesn't reach
   the app.
5. Open <https://career.jaywithers.uk/login>, choose **Sign in with Microsoft**,
   and check you land on the home page.

You are always on the list, from the `TF_VAR_KEY_VAULT_ADMINISTRATOR_OBJECT_IDS`
secret github-repos sets.

**To add someone else**, whether or not they have a Microsoft account:

1. In the [Entra admin center](https://entra.microsoft.com), choose **Users →
   New user → Invite external user** and enter their email address. They accept
   the emailed invitation; without a Microsoft account, they sign in with a code
   Microsoft emails them.
2. Under **Enterprise applications → career → Users and groups**, add them.
3. Copy the **Object ID** from their user page. Run this, and paste the list
   when it asks, as JSON on one line: `["<object id>", "<object id>"]`.

   ```bash
   gh secret set TF_VAR_MICROSOFT_GUEST_OBJECT_IDS --env dev --repo jay-withers/career
   ```

   It replaces the whole list and can't be read back, so give everyone's ID each
   time, not just the new one. Never commit an ID or put it in a variable:
   variables are printed in the public logs.
4. Start a new cd-terraform run. Only once it has finished successfully, run
   cd-publish with the live release's tag: started by hand, cd-publish doesn't
   wait, and would deploy the old list.

They see and can change everything here, as you can.

**To remove someone**, set the secret again with everyone but them, and repeat
step 4, which ends their session. If nobody is left, delete the secret instead:
`gh secret delete TF_VAR_MICROSOFT_GUEST_OBJECT_IDS --env dev --repo jay-withers/career`.
Then remove them from **Users and groups**. If they know the passcode, change
that too, which signs everyone out: run the `APP-PASSCODE` command `make secrets`
prints, then start a new revision:

```bash
az containerapp update --resource-group rg-career-dev --name ca-career-dev \
  --set-env-vars "PASSCODE_CHANGED=$(date +%s)" --output none
```

**To turn it off**, delete the `microsoft_client_id` line, merge, and once
cd-terraform has finished successfully, run cd-publish with the live release's
tag. The button goes, and everyone who used it is signed
out. Then delete the app registration.

If the button is missing, look in `make logs` for "microsoft sign-in is off",
which names the setting at fault, or "can't be read". Neither is there while the
client ID is empty. If signing in fails, look for "microsoft sign-in failed".

## Asking Claude about your career

`/mcp` is a read-only [MCP](https://modelcontextprotocol.io) server, so a Claude
app can answer "which new jobs are hybrid and near home?" or "what should I learn
next?" from the app. It is off until you give it a token.

| Tool | Returns |
| --- | --- |
| `career_profile` | Roles with their skills, certifications, skills not tied to a role, and the job preferences |
| `job_listings` | Jobs best match first, new ones unless another status is asked for, optionally by board, date first seen, minimum score or a word in the advert. Each with its link, how it is worked and how far it is from home, but not the advert. Also how many jobs have each status and when the pipeline last ran |
| `job_listing` | One job's advert, and how it scores against the profile now: each preference checked, distance included, and the skills it mentions and misses |
| `market_insights` | What the Insights page shows: your most in-demand skills, the most common titles and the advancement guidance |

**Everything stored is readable** except each listing's raw payload, the job
board's own copy of the advert the listing already carries, and what a tool
returns goes to Claude. Never sent: secrets, the passcode, this token and the API
keys. As on the Jobs page, new jobs your preferences exclude are left out unless
asked for, and a link is sent only if it is a website. Long lists come a page at
a time, and a cut answer says how to get the rest.

To set it up:

1. Make a long random token (`openssl rand -hex 32`) and keep it in your
   password manager.
2. Store it with the `MCP-TOKEN` command `make secrets` prints: run it, paste
   the token, then press Enter and Ctrl+D. It reads what you paste, so the token
   stays out of your shell history.
3. Start a new revision, so the app reads it:

   ```bash
   az containerapp update --resource-group rg-career-dev --name ca-career-dev \
     --set-env-vars "MCP_TOKEN_CHANGED=$(date +%s)"
   ```

4. In claude.ai, add a custom connector with the URL
   `https://career.jaywithers.uk/mcp` and the token as its API key, which
   claude.ai sends as `Authorization: Bearer <token>`.

The token opens `/mcp` only, never the pages, and neither the passcode nor
Microsoft sign-in opens `/mcp`. Without the right one it answers 401; with none set up, 404; and 503 when
the secret can't be read.

**The app keeps what it read** until its replica stops, the finding that there
was no token included, which is why step 3 doesn't wait for it to scale to zero.

To change the token, store a new one as in step 2, repeat step 3, then give the
connector in claude.ai the new one. To turn `/mcp` off, disable the secret and
repeat step 3: it then answers 503.

```bash
az keyvault secret set-attributes --name MCP-TOKEN --enabled false \
  --vault-name "$(terraform -chdir=terraform output -raw key_vault_name)"
```

## Errors and slow pages in Sentry

The app and the three scheduled jobs send their own errors to
[Sentry](https://sentry.io) (EU), as the service `career`, and the app sends how long its
pages took. Application Insights and
Azure's logs carry on beside it, and nothing here depends on Sentry: without its
address (the DSN), or when it is down, the app and the jobs work as before. A page
that fails waits up to 2 seconds for its report to go, and starting waits up to 10 for
Key Vault to hand over the DSN.

- **Sent:** each crashed page, `/mcp` tool or job, and each line logged at ERROR, with
  the version, environment, job (`pipeline`, `digest` or `backup`), logger, the line's
  fixed text, a page's method and route (`/profile/roles/{mark}`, never the address
  asked for), and the exception's type and where in the code it happened. Each process
  sends at most 20 an hour, 10 of them from one log line and 5 with one cause.
- **Each page's timing:** its method, route, status and how long it took, and the same for
  each outside call it waited on, by host name only. Not health checks, static files or the
  sign-in callback. Each process sends at most 1,500 pages and calls an hour.
- **Not sent:** anything the profile or the job list holds or anyone types, the job
  titles and place searched for, the values put into a log line, exception messages,
  query strings, headers, bodies, cookies, IP addresses, who signed in, and warnings.
- **Sends nothing:** anything off Container Apps (`make run`, `make pipeline`, tests),
  and every other command, `selfcheck` and `digest --preview` included. A job board
  that is down, or guidance the model refuses, is a warning, so it is only in Azure's
  logs. So is an app that can't start.

**The lines the app writes to Azure's logs leave out the same things**, but for
adverts' IDs on Reed, and a few about storage, Key Vault or the backup that quote that
service's own error. A traceback there shows each exception's type and lines but not
its message, and a save that breaks a rule is logged only as how many problems are in
which lists. What is recorded about requests is not the app's own lines, and holds more:

- **Application Insights** gets each request's full address, query string included,
  and the IP address the app saw it come from. After a job is moved, the query string has its ID,
  and an ID from Google has the job's title encoded in it. Left out are the health
  checks and Microsoft's callback.
- It also gets the address of each call the app makes, except SerpApi's. If Reed is
  turned on, that has the titles and place searched for.
- **Azure's own request log** for the shared environment (`ContainerAppHTTPLogs`) is
  outside this app's control.

To set it up:

1. In Sentry, open the project's **Settings**, then **Client Keys (DSN)**, and copy the
   DSN. This repo is public, so never put it in a file here.
2. Store it with the `SENTRY-DSN` command `make secrets` prints: run it, paste the DSN,
   then press Enter and Ctrl+D. The jobs read it on their next run.
3. Start a new revision, as the app reads it only when it starts:

   ```bash
   az containerapp update --resource-group rg-career-dev --name ca-career-dev \
     --set-env-vars "SENTRY_DSN_CHANGED=$(date +%s)" --output none
   ```

4. Look in `make logs` for a `Sentry is off` warning, which means the DSN couldn't be
   read or is malformed. With none stored, or one Sentry itself refuses, the app says
   nothing.

To turn it off, disable the secret and repeat step 3. The app and the jobs then log one
`Sentry is off` warning each time they start.

```bash
az keyvault secret set-attributes --name SENTRY-DSN --enabled false \
  --vault-name "$(terraform -chdir=terraform output -raw key_vault_name)"
```

## CI/CD

Every workflow calls a shared one in
[jay-withers/workflows](https://github.com/jay-withers/workflows), pinned by
SHA.

- **ci-pre-commit**, **ci-python** (pytest, mypy, ruff and
  90% coverage floors),
  **ci-container-build** (build plus Trivy) and **ci-terraform** (validate,
  then a real plan of dev commented on the PR) on pull requests.
  **ci-codeql** scans the workflows.
- **cd-tag** → **cd-publish**: a release on every merge; when app files
  changed, the image is published to
  `ghcr.io/jay-withers/career/career` and deployed as above.
- **cd-terraform**: applies dev on merge, before the release deploys. A plan
  that deletes or replaces anything applies nothing: it opens a
  `terraform-pending` issue, and **Actions → cd-terraform → Run workflow**
  applies it.
- **schedule-drift**: a nightly plan of dev, recorded in the platform's
  `OpsEvents_CL` table. **manual-terraform-unlock** releases a stuck state
  lock.

## Structure

```text
src/career/
  settings.py     # config + secret resolution (env → .env → Key Vault)
  model.py        # Profile/Role/Certification and JobsDocument/JobListing — frozen dataclasses, hand-written JSON
  store.py        # read-whole/write-whole blob (or local file) storage for both documents, with ETag concurrency
  matching.py     # rule-based relevance scoring of a listing against the profile
  insights.py     # market insights: skill/title frequency across cached listings
  advancement.py  # the one LLM call in the app: career-advancement gap analysis
  pipeline.py     # orchestrates fetch → match → insights → advancement → save
  digest.py       # the weekly email of new matches, through Resend
  mcp.py          # the read-only MCP server at /mcp: what Claude can read, and how
  distance.py     # straight-line distance from home, from a small UK gazetteer
  selfcheck.py    # the post-deploy check: settings, secrets and storage
  telemetry.py    # logging, Sentry and Application Insights, flushed before exit
  tracebacks.py   # takes exceptions' messages out of the tracebacks Azure's logs get
  sources/        # one adapter per job board: google (on by default) and reed (off)
  api/            # FastAPI app: sign-in gate, routes, server-rendered Jinja2 templates
  cli.py          # career serve|pipeline|digest|show|seed|backup|restore|selfcheck
tests/            # pytest, mirroring the modules above
terraform/        # this project's own infrastructure — see terraform/README.md
Dockerfile
Makefile
```
