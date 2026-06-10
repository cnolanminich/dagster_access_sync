"""Thin wrapper over Google Workspace Directory API.

Returns: for each tracked Google group, the list of member emails. We
don't enumerate ALL users in the Workspace — only those in the PHI
groups we care about. Less data to handle, less surface area.

Requires a Google service account with domain-wide delegation enabled
for the Directory API. See README for setup steps.
"""

from typing import Dict, Set

from google.oauth2 import service_account
from googleapiclient.discovery import build

import config

SCOPES = [
    "https://www.googleapis.com/auth/admin.directory.group.readonly",
    "https://www.googleapis.com/auth/admin.directory.group.member.readonly",
]


def _build_directory_service():
    credentials = service_account.Credentials.from_service_account_file(
        config.GOOGLE_SERVICE_ACCOUNT_KEY_FILE,
        scopes=SCOPES,
    ).with_subject(config.GOOGLE_ADMIN_USER_EMAIL)
    return build("admin", "directory_v1", credentials=credentials, cache_discovery=False)


def list_group_members(group_email: str) -> Set[str]:
    """All ACTIVE member emails of `group_email`. Recursive group nesting NOT followed."""
    service = _build_directory_service()
    members: Set[str] = set()
    page_token = None

    while True:
        resp = (
            service.members()
            .list(groupKey=group_email, pageToken=page_token, maxResults=200)
            .execute()
        )
        for m in resp.get("members", []):
            if m.get("status") == "ACTIVE" and m.get("type") == "USER":
                email = m.get("email", "").lower()
                if email:
                    members.add(email)
        page_token = resp.get("nextPageToken")
        if not page_token:
            break

    return members


def list_all_entitled_users(
    entitlements: list,
) -> Dict[str, Set[int]]:
    """Returns: { user_email_lower : set(deployment_id) } across all tracked groups.

    This is the desired-state map the reconciler diffs against Dagster+'s
    current-state map.
    """
    desired: Dict[str, Set[int]] = {}

    for entitlement in entitlements:
        members = list_group_members(entitlement.google_group_email)
        print(
            f"  [google] {entitlement.google_group_email}: "
            f"{len(members)} members"
        )
        for email in members:
            desired.setdefault(email, set()).add(entitlement.deployment_id)

    return desired
