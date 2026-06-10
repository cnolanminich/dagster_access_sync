# Usage guide

Task-oriented how-to. For one-time setup (service accounts, tokens, env vars,
Cloud Run deployment), see **README.md** — this doc assumes that's done and the
four env vars are set:

| Variable | What it is |
|---|---|
| `DAGSTER_CLOUD_ORGANIZATION` | Your org slug (the `<org>` in `<org>.dagster.cloud`) |
| `DAGSTER_CLOUD_API_TOKEN` | An **Org-Admin service-user** token |
| `GOOGLE_SERVICE_ACCOUNT_KEY_FILE` | Path to the Google service-account JSON (sync only) |
| `GOOGLE_ADMIN_USER_EMAIL` | Workspace admin to impersonate (sync only) |

```bash
pip install -r requirements.txt
```

---

## Which tool do I want?

| I want to… | Use | Source of truth | Plan |
|---|---|---|---|
| Grant deployment access from a Google group, automatically | `python sync.py` | Google group | any |
| Keep a **team's** membership in lockstep with a Google group | `python team_sync.py` | Google group | Enterprise |
| Let an eng manager add/remove a person on a team, by hand | `python teams_cli.py …` | the human | Enterprise |

> **One deployment, one pattern.** Don't drive a single deployment's access from
> both per-user grants (`sync.py`) and team grants (`team_sync.py`). Both
> entrypoints warn you on startup if they detect overlap. See README → "Two patterns".

---

## A. Eng-manager CLI (`teams_cli.py`)

The everyday, human-facing tool. People are addressed by **email** — you never
deal with internal user IDs.

```bash
# See all teams and how many members each has
python teams_cli.py list

# See who's on a team
python teams_cli.py members "Platform Engineering"

# Add someone (invites them to the org first if they're new)
python teams_cli.py add alice@example.com "Platform Engineering"

# Remove someone
python teams_cli.py remove bob@example.com "Platform Engineering"

# Create a team (idempotent — safe to re-run)
python teams_cli.py create "Data Science"

# Give a team a role on a deployment (VIEWER | LAUNCHER | EDITOR | ADMIN | CATALOG_VIEWER)
python teams_cli.py grant "Platform Engineering" 101 LAUNCHER
```

Every command is **idempotent** and prints exactly what it changed (or "nothing
to do"). Team names are matched case-insensitively.

**Good first command** (read-only, confirms auth + Enterprise access works):
```bash
python teams_cli.py list
```
If that returns `UnauthorizedError`, the token isn't Org Admin or the org isn't
on Enterprise.

### Giving this to eng managers

Two options:
- **Shared service token** — hand them the env vars; simplest, but actions are
  attributed to the service user in the audit log.
- **Their own tokens** — each manager creates a personal token with team-edit
  rights; actions are attributed to them. Better audit trail.

---

## B. Automated sync — per-user grants (`sync.py`)

Maps each Google group to a deployment role in `config.py → ENTITLEMENTS`:

```python
ENTITLEMENTS = [
    DeploymentEntitlement(
        google_group_email="data-team@example.com",
        deployment_id=101,
        grant="VIEWER",
    ),
]
```

Run it:
```bash
python sync.py
```

Each run reads the groups, reads current Dagster+ grants, and applies the diff
(adds users to the org, grants/revokes deployment access). Idempotent. Run on a
schedule — see README for the Cloud Run Job + Cloud Scheduler recipe.

Look up deployment IDs:
```bash
dg api deployment list --json | jq '.[] | {id, name}'
```

---

## C. Automated sync — team membership (`team_sync.py`)

Maps each Google group to a **team** in `config.py → TEAM_MAPPINGS`:

```python
TEAM_MAPPINGS = [
    TeamMapping(
        google_group_email="platform-eng@example.com",
        team_name="Platform Engineering",
        deployment_grants=((101, "VIEWER"),),  # optional; or set perms in the UI / via `grant`
    ),
]
```

Run it:
```bash
python team_sync.py
```

Each run ensures the team exists, then makes the team's membership match the
Google group (inviting new users to the org as needed), and optionally re-applies
the team's deployment grants. Idempotent; schedule it like `sync.py`.

> **Deploys the same as `sync.py`.** `team_sync.py` is the same shape of one-shot,
> idempotent reconciler, so it runs as a **Cloud Run Job + Cloud Scheduler** exactly
> like `sync.py` — same image and env vars. Two differences: override the container
> entrypoint to `team_sync.py` (the `Dockerfile` defaults to `sync.py`), and the token
> must be Enterprise-capable with `EDIT_TEAMS`. See README → "Running `team_sync.py`
> in Cloud Run too".

**When to use this over per-user grants:** when you want authorization attached
once to a team (cleaner audit, one place to manage roles) and membership to flow
from the group.

---

## Onboarding a new group/team

1. Look up the deployment ID: `dg api deployment list --json | jq '.[] | {id, name}'`
2. Add one entry to `ENTITLEMENTS` (per-user) **or** `TEAM_MAPPINGS` (team) in `config.py`.
3. PR-review + merge. The next sync tick picks it up.

## Auditing

- **Dagster+ audit log** (Organization Settings → Audit Log) — every permission
  and team change with actor + timestamp + target.
- **Sync logs** — each `sync.py` / `team_sync.py` run prints its full diff and
  every mutation to stdout (captured by Cloud Logging in production).

## Troubleshooting

| Symptom | Likely cause |
|---|---|
| `UnauthorizedError` on any team command | Token isn't Org Admin, or org isn't Enterprise (teams are Enterprise-gated) |
| `add` says "invited but no userId yet" | The invite just landed; re-run in a moment — the user appears in the org map on the next read |
| `no team named …` | Run `teams_cli.py list` for exact names, or `create` it first |
| Startup `[WARNING] deployment(s) … governed by BOTH` | A deployment is in both `ENTITLEMENTS` and a team's `deployment_grants` — pick one |
