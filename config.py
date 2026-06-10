"""Configuration — the only file you edit per-customer.

Maps each PHI Google Group to the Dagster+ deployment its members
should have access to. Add a new PHI scope = add a new entry here.

Deployment IDs are integers; look them up once via:

    dg api deployment list --json | jq '.[] | {id, name}'

…or via the GraphQL query `{ deployments { id name } }` in the playground.
"""

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class DeploymentEntitlement:
    """One Google group → one Dagster+ deployment, with the role to grant."""
    google_group_email: str          # e.g. "customer_a_phi@example.com"
    deployment_id: int               # Dagster+ deployment ID
    grant: str = "VIEWER"            # PermissionGrant enum: VIEWER | LAUNCHER | EDITOR | ADMIN | CATALOG_VIEWER
    deployment_name: str = ""        # for logs / diagnostics only


# ──────────────────────────────────────────────────────────────────────────────
# The mapping. Add a new line here per new customer / PHI scope.
# ──────────────────────────────────────────────────────────────────────────────

ENTITLEMENTS = [
    DeploymentEntitlement(
        google_group_email="customer_a_phi@example.com",
        deployment_id=101,
        grant="VIEWER",
        deployment_name="customer_a",
    ),
    DeploymentEntitlement(
        google_group_email="customer_b_phi@example.com",
        deployment_id=102,
        grant="LAUNCHER",   # let customer B users trigger materializations
        deployment_name="customer_b",
    ),
    DeploymentEntitlement(
        google_group_email="customer_c_phi@example.com",
        deployment_id=103,
        grant="VIEWER",
        deployment_name="customer_c",
    ),
    # Add more entries here as new customers onboard.
]


# ──────────────────────────────────────────────────────────────────────────────
# Team mapping (used by team_sync.py — Enterprise only).
#
# Each Google group maps to a Dagster+ TEAM. team_sync.py reconciles the
# group's membership into the team's membership. Permissions are attached to
# the team once (in the UI, or via the optional `deployment_grants` below);
# this keeps membership and authorization cleanly separated, which is the
# main reason to prefer teams over per-user grants.
# ──────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class TeamMapping:
    """One Google group → one Dagster+ team."""
    google_group_email: str          # e.g. "platform-eng@example.com"
    team_name: str                   # Dagster+ team name (created if absent)
    # Optional: deployment grants to (re)apply to the team on each sync.
    # List of (deployment_id, grant). Leave empty to manage permissions in the UI.
    deployment_grants: tuple = ()    # e.g. ((101, "VIEWER"), (102, "LAUNCHER"))


TEAM_MAPPINGS = [
    TeamMapping(
        google_group_email="platform-eng@example.com",
        team_name="Platform Engineering",
        deployment_grants=(),
    ),
    # Add more entries here as new teams onboard.
]


# ──────────────────────────────────────────────────────────────────────────────
# IMPORTANT: don't govern one deployment with BOTH patterns.
#
# A deployment's access should be driven by EITHER `ENTITLEMENTS` (per-user
# grants, sync.py) OR `TEAM_MAPPINGS[*].deployment_grants` (team grants,
# team_sync.py) — not both. If you mix them on the same deployment you're
# managing the same access two ways, and the reconcilers can fight each other
# (sync.py only diffs user grants; team membership grants access independently).
#
# Both entrypoints call this on startup and print a warning if they overlap.
# ──────────────────────────────────────────────────────────────────────────────


def deployments_governed_by_both() -> set:
    """Deployment IDs that appear in BOTH ENTITLEMENTS and a team's grants."""
    grant_deployments = {e.deployment_id for e in ENTITLEMENTS}
    team_deployments = {
        deployment_id
        for mapping in TEAM_MAPPINGS
        for (deployment_id, _grant) in mapping.deployment_grants
    }
    return grant_deployments & team_deployments


def warn_on_overlap() -> None:
    """Print a loud warning if any deployment is governed by both patterns."""
    overlap = deployments_governed_by_both()
    if overlap:
        print(
            "  [WARNING] deployment(s) "
            f"{sorted(overlap)} are governed by BOTH per-user ENTITLEMENTS and "
            "team deployment_grants. Pick one pattern per deployment — otherwise "
            "the two reconcilers manage the same access independently."
        )


# ──────────────────────────────────────────────────────────────────────────────
# Environment-sourced credentials
# ──────────────────────────────────────────────────────────────────────────────

DAGSTER_CLOUD_ORGANIZATION = os.environ["DAGSTER_CLOUD_ORGANIZATION"]
DAGSTER_CLOUD_API_TOKEN = os.environ["DAGSTER_CLOUD_API_TOKEN"]
DAGSTER_CLOUD_GRAPHQL_URL = (
    f"https://{DAGSTER_CLOUD_ORGANIZATION}.dagster.cloud/graphql"
)

# Path to the Google service account JSON with domain-wide delegation
# configured for the Directory API scopes (see README).
GOOGLE_SERVICE_ACCOUNT_KEY_FILE = os.environ["GOOGLE_SERVICE_ACCOUNT_KEY_FILE"]
GOOGLE_ADMIN_USER_EMAIL = os.environ["GOOGLE_ADMIN_USER_EMAIL"]   # the admin to impersonate
