"""Thin wrapper over the Dagster+ GraphQL API.

Uses ONLY the mutations + queries we verified against the live schema:

  - `addUserToOrganization(email)` — invite a user to the org
  - `createOrUpdateUserPermissions(userPermission: ...)` — grant a deployment-scoped permission
  - `removeUserPermissions(userPermission: ...)` — revoke
  - `usersOrError` query — read current state

Authenticated as a SERVICE USER (not a personal user token). Create one via:
  Dagster+ UI → Organization Settings → Service Users → New
…then mint a token and set DAGSTER_CLOUD_API_TOKEN. The service user needs
org-admin permissions so it can manage other users' deployment grants.
"""

from typing import Any, Dict, List, Set

import requests

import config

HEADERS = {
    "Content-Type": "application/json",
    "Dagster-Cloud-Api-Token": config.DAGSTER_CLOUD_API_TOKEN,
}


def _execute(query: str, variables: Dict[str, Any]) -> Dict[str, Any]:
    resp = requests.post(
        config.DAGSTER_CLOUD_GRAPHQL_URL,
        headers=HEADERS,
        json={"query": query, "variables": variables},
        timeout=30,
    )
    resp.raise_for_status()
    body = resp.json()
    if "errors" in body:
        raise RuntimeError(f"GraphQL errors: {body['errors']}")
    return body["data"]


# ──────────────────────────────────────────────────────────────────────────────
# Mutations
# ──────────────────────────────────────────────────────────────────────────────

_ADD_USER = """
mutation AddUserToOrganization($email: String!) {
  addUserToOrganization(email: $email) {
    __typename
    ... on AddUserToOrganizationSuccess { email }
    ... on UserLimitError { message }
    ... on UnauthorizedError { message }
    ... on PythonError { message }
  }
}
"""

_UPDATE_PERMISSIONS = """
mutation UpdateUserPermissions($userPermission: CreateOrUpdateCloudUserPermissionsInput!) {
  createOrUpdateUserPermissions(userPermission: $userPermission) {
    __typename
    ... on DagsterCloudUserWithScopedPermissionGrants {
      user { email }
    }
    ... on UserNotFoundError { message }
    ... on UnauthorizedError { message }
  }
}
"""

_REMOVE_PERMISSIONS = """
mutation RemoveUserPermissions($userPermission: RemoveUserPermissionsInput!) {
  removeUserPermissions(userPermission: $userPermission) {
    __typename
    ... on DagsterCloudUserWithScopedPermissionGrants {
      user { email }
    }
    ... on UnauthorizedError { message }
  }
}
"""

_LIST_USERS = """
query UsersWithGrants {
  usersOrError {
    ... on DagsterCloudUsersWithScopedPermissionGrants {
      users {
        user { email userId }
        deploymentPermissionGrants {
          deploymentId
          grant
          deploymentScope
        }
      }
    }
  }
}
"""


# ──────────────────────────────────────────────────────────────────────────────
# Public API
# ──────────────────────────────────────────────────────────────────────────────


def add_user_to_org(email: str) -> None:
    """Idempotent — if the user already exists, Dagster+ returns success."""
    print(f"  [dagster+] addUserToOrganization({email})")
    _execute(_ADD_USER, {"email": email})


def grant_deployment_access(email: str, deployment_id: int, grant: str) -> None:
    """Grant `email` the given `grant` at `deployment_id` scope."""
    print(
        f"  [dagster+] createOrUpdateUserPermissions("
        f"{email}, dep={deployment_id}, grant={grant})"
    )
    _execute(
        _UPDATE_PERMISSIONS,
        {
            "userPermission": {
                "email": email,
                "deploymentId": deployment_id,
                "grant": grant,
                "deploymentScope": "DEPLOYMENT",
                "locationGrants": [],
            }
        },
    )


def revoke_deployment_access(email: str, deployment_id: int) -> None:
    """Remove `email`'s permission at `deployment_id` scope."""
    print(
        f"  [dagster+] removeUserPermissions("
        f"{email}, dep={deployment_id})"
    )
    _execute(
        _REMOVE_PERMISSIONS,
        {
            "userPermission": {
                "email": email,
                "deploymentId": deployment_id,
                "deploymentScope": "DEPLOYMENT",
            }
        },
    )


def list_users_with_grants() -> Dict[str, Set[int]]:
    """Returns: { email_lower : set(deployment_id_currently_granted) }.

    This is the current-state map the reconciler diffs against the
    desired-state map from Google Workspace.
    """
    data = _execute(_LIST_USERS, {})
    out: Dict[str, Set[int]] = {}
    users_payload = data.get("usersOrError", {}).get("users", []) or []
    for entry in users_payload:
        email = (entry.get("user") or {}).get("email", "").lower()
        if not email:
            continue
        out[email] = set()
        for grant in entry.get("deploymentPermissionGrants", []) or []:
            dep_id = grant.get("deploymentId")
            scope = grant.get("deploymentScope")
            if dep_id is not None and scope == "DEPLOYMENT":
                out[email].add(int(dep_id))
    return out


def list_user_ids_by_email() -> Dict[str, int]:
    """Returns: { email_lower : userId }.

    Team mutations (addMemberToTeam / removeMemberFromTeam) take a numeric
    `userId`, NOT an email — so the team flows resolve through this map.
    A user only appears here once they exist in the org (i.e. after
    `addUserToOrganization`), even if they haven't accepted the invite yet.
    """
    data = _execute(_LIST_USERS, {})
    out: Dict[str, int] = {}
    users_payload = data.get("usersOrError", {}).get("users", []) or []
    for entry in users_payload:
        user = entry.get("user") or {}
        email = user.get("email", "").lower()
        user_id = user.get("userId")
        if email and user_id is not None:
            out[email] = int(user_id)
    return out
