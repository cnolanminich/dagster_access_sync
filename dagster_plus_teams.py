"""Thin wrapper over the Dagster+ *team* GraphQL API.

Companion to `dagster_plus_client.py` (which manages user-level deployment
grants). This module manages TEAMS and team membership.

Uses ONLY mutations/queries verified against the live schema
(ursula/graphql/schema/users.py):

  - `teamPermissions` query                       — read teams + members + grants
  - `createOrUpdateTeam(name)`                    — idempotent upsert by name
  - `addMemberToTeam(teamId, memberId)`           — memberId is the numeric userId
  - `removeMemberFromTeam(teamId, memberId)`
  - `deleteTeam(teamId)` / `renameTeam(teamId, name)`
  - `createOrUpdateTeamPermission(teamId, grant, deploymentScope, deploymentId)`

IMPORTANT constraints baked into the server schema:
  * Teams are ENTERPRISE-gated. Every mutation calls `_check_team_enterprise`.
  * `EDIT_TEAMS` permission is required — the service-user token must be Org Admin.
  * `addMemberToTeam` does NOT invite: the user must already exist in the org
    (call `dagster_plus_client.add_user_to_org` first), and you pass their
    integer `userId`, not their email.
"""

from dataclasses import dataclass
from typing import Any, Dict, List, Optional

# Reuse the authenticated transport from the user-grant client.
from dagster_plus_client import _execute


# ──────────────────────────────────────────────────────────────────────────────
# Data model
# ──────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Team:
    """A Dagster+ team. `id` is the team UUID used by every team mutation."""
    id: str
    name: str
    member_ids: frozenset  # frozenset[int] of userIds


# ──────────────────────────────────────────────────────────────────────────────
# Queries / mutations (verbatim from the verified schema)
# ──────────────────────────────────────────────────────────────────────────────

_LIST_TEAMS = """
query Teams {
  teamPermissions {
    id
    team {
      name
      members { userId name }
    }
  }
}
"""

_CREATE_OR_UPDATE_TEAM = """
mutation CreateOrUpdateTeam($name: String!) {
  createOrUpdateTeam(name: $name) {
    __typename
    ... on CreateOrUpdateTeamSuccess { team { id name } }
    ... on UnauthorizedError { message }
    ... on PythonError { message }
  }
}
"""

_ADD_MEMBER = """
mutation AddMemberToTeam($teamId: String!, $memberId: Int!) {
  addMemberToTeam(teamId: $teamId, memberId: $memberId) {
    __typename
    ... on AddMemberToTeamSuccess { team { id name } }
    ... on UserLimitError { message }
    ... on UnauthorizedError { message }
    ... on PythonError { message }
  }
}
"""

_REMOVE_MEMBER = """
mutation RemoveMemberFromTeam($teamId: String!, $memberId: Int!) {
  removeMemberFromTeam(teamId: $teamId, memberId: $memberId) {
    __typename
    ... on RemoveMemberFromTeamSuccess { team { id name } }
    ... on UnauthorizedError { message }
    ... on PythonError { message }
  }
}
"""

_DELETE_TEAM = """
mutation DeleteTeam($teamId: String!) {
  deleteTeam(teamId: $teamId) {
    __typename
    ... on DeleteTeamSuccess { teamId }
    ... on UnauthorizedError { message }
    ... on PythonError { message }
  }
}
"""

_SET_TEAM_PERMISSION = """
mutation CreateOrUpdateTeamPermission(
  $teamId: String!,
  $grant: PermissionGrant!,
  $deploymentScope: PermissionDeploymentScope!,
  $deploymentId: Int,
  $locationGrants: [LocationScopedGrantInput!]!
) {
  createOrUpdateTeamPermission(
    teamId: $teamId,
    grant: $grant,
    deploymentScope: $deploymentScope,
    deploymentId: $deploymentId,
    locationGrants: $locationGrants
  ) {
    __typename
    ... on CreateOrUpdateTeamPermissionSuccess { id }
    ... on UnauthorizedError { message }
    ... on UserLimitError { message }
    ... on PythonError { message }
  }
}
"""


def _unwrap(payload: Dict[str, Any], field: str) -> Dict[str, Any]:
    """Raise on the error union members; return the success payload otherwise."""
    result = payload.get(field) or {}
    typename = result.get("__typename", "")
    if typename.endswith("Error") or "message" in result:
        raise RuntimeError(f"{field} failed ({typename}): {result.get('message')}")
    return result


# ──────────────────────────────────────────────────────────────────────────────
# Public API
# ──────────────────────────────────────────────────────────────────────────────


def list_teams() -> List[Team]:
    """All teams in the org, with their current member userIds."""
    data = _execute(_LIST_TEAMS, {})
    teams: List[Team] = []
    for entry in data.get("teamPermissions", []) or []:
        team = entry.get("team") or {}
        member_ids = frozenset(
            int(m["userId"]) for m in (team.get("members") or []) if m.get("userId") is not None
        )
        teams.append(Team(id=entry["id"], name=team.get("name", ""), member_ids=member_ids))
    return teams


def get_team_by_name(name: str) -> Optional[Team]:
    """Case-insensitive lookup. Returns None if no such team."""
    target = name.strip().lower()
    for team in list_teams():
        if team.name.strip().lower() == target:
            return team
    return None


def create_or_update_team(name: str) -> Team:
    """Idempotent upsert by name. Returns the team (with its UUID).

    Note: the create path returns no members; callers that need the member
    list should re-read via `get_team_by_name`.
    """
    print(f"  [dagster+] createOrUpdateTeam({name!r})")
    data = _execute(_CREATE_OR_UPDATE_TEAM, {"name": name})
    team = _unwrap(data, "createOrUpdateTeam")["team"]
    return Team(id=team["id"], name=team["name"], member_ids=frozenset())


def ensure_team(name: str) -> Team:
    """Return the existing team by name, creating it if absent. Member list populated."""
    existing = get_team_by_name(name)
    if existing is not None:
        return existing
    created = create_or_update_team(name)
    # Re-read so member_ids is populated (empty for a brand-new team).
    return get_team_by_name(created.name) or created


def add_member(team_id: str, user_id: int) -> None:
    print(f"  [dagster+] addMemberToTeam(team={team_id}, userId={user_id})")
    _unwrap(_execute(_ADD_MEMBER, {"teamId": team_id, "memberId": user_id}), "addMemberToTeam")


def remove_member(team_id: str, user_id: int) -> None:
    print(f"  [dagster+] removeMemberFromTeam(team={team_id}, userId={user_id})")
    _unwrap(
        _execute(_REMOVE_MEMBER, {"teamId": team_id, "memberId": user_id}),
        "removeMemberFromTeam",
    )


def delete_team(team_id: str) -> None:
    print(f"  [dagster+] deleteTeam(team={team_id})")
    _unwrap(_execute(_DELETE_TEAM, {"teamId": team_id}), "deleteTeam")


def set_team_deployment_permission(
    team_id: str,
    grant: str,
    deployment_id: int,
) -> None:
    """Grant a team `grant` (VIEWER | LAUNCHER | EDITOR | ADMIN | ...) on a deployment."""
    print(
        f"  [dagster+] createOrUpdateTeamPermission("
        f"team={team_id}, dep={deployment_id}, grant={grant})"
    )
    _unwrap(
        _execute(
            _SET_TEAM_PERMISSION,
            {
                "teamId": team_id,
                "grant": grant,
                "deploymentScope": "DEPLOYMENT",
                "deploymentId": deployment_id,
                "locationGrants": [],
            },
        ),
        "createOrUpdateTeamPermission",
    )
