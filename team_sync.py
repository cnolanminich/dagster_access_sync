"""team_sync.py — reconcile Google Groups → Dagster+ TEAM membership.

Sibling of sync.py. Where sync.py manages per-user deployment *grants*,
this manages team *membership*: each Google group in config.TEAM_MAPPINGS
becomes the source of truth for one Dagster+ team's members. Attach the
team's permissions once (UI, or config `deployment_grants`) and membership
flows automatically.

On each tick, per team:
  1. Read the Google group's member emails (desired members).
  2. Ensure the Dagster+ team exists.
  3. Read the team's current members (by userId → email).
  4. Diff:
       - in Google, not on team  → invite to org if needed, then addMemberToTeam
       - on team, not in Google   → removeMemberFromTeam
  5. (Optional) re-apply the team's configured deployment grants.

Idempotent and safe to re-run. Requires an Enterprise plan and an Org-Admin
service-user token (team APIs are Enterprise-gated and need EDIT_TEAMS).
"""

from typing import Dict, Set

import config
import dagster_plus_client as dagster
import dagster_plus_teams as teams
import google_directory_client as google


def reconcile() -> None:
    print("=== team sync starting ===")
    config.warn_on_overlap()

    if not config.TEAM_MAPPINGS:
        print("No TEAM_MAPPINGS configured — nothing to do.")
        return

    # email → userId for everyone already in the org. Refetched after invites.
    print("[setup] Reading org user → id map from Dagster+…")
    email_to_id: Dict[str, int] = dagster.list_user_ids_by_email()
    id_to_email: Dict[int, str] = {uid: email for email, uid in email_to_id.items()}
    print(f"  {len(email_to_id)} users currently in the org.")

    for mapping in config.TEAM_MAPPINGS:
        print(f"\n--- {mapping.team_name}  ⟵  {mapping.google_group_email} ---")

        # 1. Desired members from Google.
        desired_emails: Set[str] = google.list_group_members(mapping.google_group_email)
        print(f"  [google] {len(desired_emails)} members in group")

        # 2. Ensure the team exists.
        team = teams.ensure_team(mapping.team_name)

        # 3. Current members (userId → email). userIds not in the org map are
        #    surfaced rather than silently dropped.
        current_emails: Set[str] = set()
        for uid in team.member_ids:
            email = id_to_email.get(uid)
            if email is None:
                print(f"  [warn] team member userId={uid} not found in org map — skipping in diff")
                continue
            current_emails.add(email)
        print(f"  [dagster+] team currently has {len(team.member_ids)} members")

        to_add = desired_emails - current_emails
        to_remove = current_emails - desired_emails

        if not to_add and not to_remove:
            print("  in sync — no membership changes")
        else:
            print(f"  diff: +{len(to_add)} / -{len(to_remove)}")

        # 4a. Additions: ensure in org, resolve userId, add to team.
        for email in sorted(to_add):
            try:
                if email not in email_to_id:
                    dagster.add_user_to_org(email)
                    # Refresh the map so the new user's id is available.
                    email_to_id = dagster.list_user_ids_by_email()
                    id_to_email = {uid: e for e, uid in email_to_id.items()}
                user_id = email_to_id.get(email)
                if user_id is None:
                    print(f"  [error] {email} invited but no userId yet — will retry next tick")
                    continue
                teams.add_member(team.id, user_id)
            except Exception as e:
                print(f"  [error] add {email} to {mapping.team_name} failed: {e}")

        # 4b. Removals.
        for email in sorted(to_remove):
            user_id = email_to_id.get(email)
            if user_id is None:
                continue
            try:
                teams.remove_member(team.id, user_id)
            except Exception as e:
                print(f"  [error] remove {email} from {mapping.team_name} failed: {e}")

        # 5. (Optional) re-apply configured deployment grants on the team.
        for deployment_id, grant in mapping.deployment_grants:
            try:
                teams.set_team_deployment_permission(team.id, grant, deployment_id)
            except Exception as e:
                print(f"  [error] set team grant (dep={deployment_id}) failed: {e}")

    print("\n=== team sync complete ===")


if __name__ == "__main__":
    reconcile()
