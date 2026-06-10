# Google Groups → Dagster+ permissions sync

Equivalent to AWS `ssosync`, but for Dagster+. Reads each tracked
Google Group's membership, reconciles into per-user-per-deployment
permission grants in Dagster+ via its GraphQL API. Idempotent and safe
to re-run.

## What's in this repo

| File | Purpose |
|---|---|
| `sync.py` | **User-grant** reconciliation loop — group → per-user deployment grants (entrypoint) |
| `team_sync.py` | **Team** reconciliation loop — group → Dagster+ team membership (entrypoint, Enterprise) |
| `teams_cli.py` | Manual eng-manager CLI — add/remove people on teams by email (Enterprise) |
| `config.py` | The only file you edit per new customer — `ENTITLEMENTS` (grants) + `TEAM_MAPPINGS` (teams) |
| `google_directory_client.py` | Reads group members from Google Workspace Directory API |
| `dagster_plus_client.py` | GraphQL wrapper over the verified user-permission mutations |
| `dagster_plus_teams.py` | GraphQL wrapper over the verified team mutations |
| `requirements.txt` | `requests`, `google-api-python-client`, `google-auth` |
| `Dockerfile` | Cloud Run-ready container |

## Two patterns, one toolkit

This repo supports **two** ways to manage Dagster+ access, sharing one GraphQL client and one Google client:

1. **User-level deployment grants** (`sync.py`) — the original. Each Google group grants its members a role on a deployment. Works on **any** Dagster+ plan.
2. **Teams** (`team_sync.py` + `teams_cli.py`) — membership lives in a Dagster+ *team*; permissions attach to the team once. Cleaner audit story and one place to manage authorization. **Enterprise-only** (the team GraphQL is gated server-side) and requires an **Org-Admin** service-user token (`EDIT_TEAMS`).

You can run both, or just one — but **govern any single deployment with only one of them**. If a deployment's access comes from per-user `ENTITLEMENTS` *and* from a team's `deployment_grants`, you're managing the same access two ways and the two reconcilers will act independently (each only knows about its own pattern). Both entrypoints call `config.warn_on_overlap()` on startup and print a warning if they detect a deployment governed by both. Rule of thumb: pick **teams** for a deployment, or **per-user grants** for a deployment — not both.

## How it works

1. For each `DeploymentEntitlement` in `config.py`, fetch the Google Group's current member list.
2. Build a `{user_email: {deployment_ids_they_should_have}}` map (the desired state).
3. Query Dagster+ for current grants (`{user_email: {deployment_ids_they_currently_have}}`).
4. Diff:
   - User in Google but not Dagster+ → `addUserToOrganization`
   - Deployment in desired but not current → `createOrUpdateUserPermissions`
   - Deployment in current but not desired → `removeUserPermissions`
5. Apply the diff.

## Setup

### 1. Google Workspace service account

Create a service account in GCP with domain-wide delegation enabled. In the Google Admin console, grant it these OAuth scopes:

- `https://www.googleapis.com/auth/admin.directory.group.readonly`
- `https://www.googleapis.com/auth/admin.directory.group.member.readonly`

Download the service account JSON key. You'll also need a Google Workspace admin email for the script to impersonate (standard pattern for Directory API access).

### 2. Dagster+ service user

In the Dagster+ UI: **Organization Settings → Service Users → New**.

- Name: `phi-sync-service`
- Permissions: Org Admin (required to manage other users' grants)

Mint a token under that service user and save it. This identity will own all permission grants/revocations — survives any individual employee leaving the company.

### 3. Configure `config.py`

Map each PHI Google group to its target Dagster+ deployment:

```python
ENTITLEMENTS = [
    DeploymentEntitlement(
        google_group_email="customer_a_phi@example.com",
        deployment_id=101,
        grant="VIEWER",
    ),
    # ... one entry per customer / PHI scope
]
```

Look up deployment IDs once via:
```bash
dg api deployment list --json | jq '.[] | {id, name}'
```

### 4. Environment variables

| Variable | What it is |
|---|---|
| `DAGSTER_CLOUD_ORGANIZATION` | Org slug, e.g. `your-org` |
| `DAGSTER_CLOUD_API_TOKEN` | Service user token from step 2 |
| `GOOGLE_SERVICE_ACCOUNT_KEY_FILE` | Path to the service account JSON |
| `GOOGLE_ADMIN_USER_EMAIL` | Workspace admin to impersonate |

### 5. Local test

```bash
pip install -r requirements.txt
python sync.py
```

You'll see a per-step trace of what it found in Google, what it found in Dagster+, and the mutations it applied (if any). First run with no users entitled = idempotent no-op.

## Production deployment (Cloud Run + Cloud Scheduler)

```bash
# Build + push the container
gcloud builds submit --tag gcr.io/$PROJECT_ID/phi-sync

# Deploy to Cloud Run (as a Job, not a Service — this is batch work)
gcloud run jobs create phi-sync \
  --image gcr.io/$PROJECT_ID/phi-sync \
  --region us-central1 \
  --service-account phi-sync@$PROJECT_ID.iam.gserviceaccount.com \
  --set-env-vars DAGSTER_CLOUD_ORGANIZATION=your-org,GOOGLE_ADMIN_USER_EMAIL=admin@example.com \
  --set-secrets DAGSTER_CLOUD_API_TOKEN=phi-sync-dagster-token:latest \
  --set-secrets GOOGLE_SERVICE_ACCOUNT_KEY_FILE=phi-sync-google-key:latest

# Schedule it (every 5 minutes — tune for your offboarding SLA)
gcloud scheduler jobs create http phi-sync-schedule \
  --schedule "*/5 * * * *" \
  --uri "https://us-central1-run.googleapis.com/apis/run.googleapis.com/v1/namespaces/$PROJECT_ID/jobs/phi-sync:run" \
  --http-method POST \
  --oauth-service-account-email phi-sync@$PROJECT_ID.iam.gserviceaccount.com \
  --location us-central1
```

Cadence guidance: sub-hour is typical for HIPAA offboarding. Every 5–15 minutes is the sweet spot. Each tick is ~5 seconds for 100 users / 5 groups, so cost is negligible.

### Running `team_sync.py` in Cloud Run too

`team_sync.py` shares this exact deployment model — it's the same kind of one-shot,
idempotent reconciler (run → apply diff → exit), so it runs as a **Cloud Run Job**
(not a Service), scheduled by Cloud Scheduler, just like `sync.py`. Same image, same
four env vars; the only differences:

- **Override the entrypoint.** The `Dockerfile` hardcodes `CMD ["python", "sync.py"]`,
  so point the Job at the team reconciler instead:

  ```bash
  gcloud run jobs create team-sync \
    --image gcr.io/$PROJECT_ID/phi-sync \
    --region us-central1 \
    --command python --args team_sync.py \
    --service-account phi-sync@$PROJECT_ID.iam.gserviceaccount.com \
    --set-env-vars DAGSTER_CLOUD_ORGANIZATION=your-org,GOOGLE_ADMIN_USER_EMAIL=admin@example.com \
    --set-secrets DAGSTER_CLOUD_API_TOKEN=phi-sync-dagster-token:latest \
    --set-secrets GOOGLE_SERVICE_ACCOUNT_KEY_FILE=phi-sync-google-key:latest
  ```

- **Token must be Enterprise + `EDIT_TEAMS`.** Team mutations are Enterprise-gated
  server-side; a standard-org token returns `UnauthorizedError`.

You can run both Jobs side by side (one for `ENTITLEMENTS`, one for `TEAM_MAPPINGS`),
each on its own schedule — just keep any single deployment governed by only one of
them (see "Two patterns" above).

## Adding a new customer

1. Create the new Dagster+ deployment (existing process).
2. Look up its `deployment_id`.
3. Add a single line to `ENTITLEMENTS` in `config.py`.
4. PR-review + merge.

That's it. The sync picks up the new entry on its next tick.

## Teams (Enterprise)

Two ways to drive teams — automated (Google as source of truth) and manual (eng managers).

### Automated: group → team membership

Map each Google group to a team in `config.py`:

```python
TEAM_MAPPINGS = [
    TeamMapping(
        google_group_email="platform-eng@example.com",
        team_name="Platform Engineering",
        deployment_grants=((101, "VIEWER"),),   # optional; or set perms in the UI
    ),
]
```

Then run the reconciler (same Cloud Run Job / Scheduler pattern as `sync.py`):

```bash
python team_sync.py
```

Each tick: ensures the team exists, diffs the Google group against the team's current members, invites new users to the org if needed, and adds/removes them. Optionally re-applies the team's deployment grants.

### Manual: the eng-manager CLI

For membership that's a human decision rather than a group's contents. Members are addressed by **email** — the CLI resolves email → userId for you.

```bash
python teams_cli.py list
python teams_cli.py members "Platform Engineering"
python teams_cli.py add    alice@example.com "Platform Engineering"   # invites to org if needed
python teams_cli.py remove bob@example.com  "Platform Engineering"
python teams_cli.py create "Data Science"
python teams_cli.py grant  "Platform Engineering" 101 LAUNCHER
```

Give eng managers a service-user token (Org Admin) via the same env vars; no Google access required for the CLI.

### How teams differ from user grants (verified against the schema)

- **Enterprise-gated** — every team mutation server-side calls `_check_team_enterprise`; standard orgs get `UnauthorizedError`.
- **Membership is by numeric `userId`, not email** — `addMemberToTeam(teamId, memberId: Int!)`. Both reconciler and CLI resolve emails through `usersOrError` first.
- **`addMemberToTeam` does not invite** — the user must already be in the org, so both flows call `addUserToOrganization` first.

## Things this toolkit deliberately does NOT do

- **Doesn't remove users from the org** if they leave all groups — just revokes their deployment grants / team membership (no access). If you want full off-org removal, uncomment the `removeUserFromOrganization` block in `sync.py` (left commented for safety on first deployment).
- **Doesn't follow nested Google groups** — direct membership only. If you nest groups, list them explicitly in `ENTITLEMENTS` / `TEAM_MAPPINGS`.
- **Doesn't reconcile custom roles** — uses built-in `VIEWER` / `LAUNCHER` grants. If you need custom roles per group (different à la carte permissions), add a `custom_role_id` field to `DeploymentEntitlement` and adjust `grant_deployment_access` to pass it through.

## Audit trail

Every mutation logs to stdout. Cloud Run captures logs to Cloud Logging automatically. For audit purposes, you've also got:

- Dagster+'s built-in audit log (Organization Settings → Audit Log) — shows every permission change with the actor (the service user) + timestamp + target user.
- The full reconciliation trace from each sync run in Cloud Logging — diffable across runs to spot drift.
