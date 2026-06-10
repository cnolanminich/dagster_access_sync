"""sync.py — reconcile Google Groups → Dagster+ deployment permissions.

Run on a schedule (Cloud Run + Cloud Scheduler is a natural fit). On each
tick:

  1. Read each tracked Google group's member list (Workspace Directory API).
  2. Read current Dagster+ user/deployment grants (GraphQL).
  3. Diff:
        - new in Google → addUserToOrganization + grant deployment access
        - removed from a Google group → revoke that deployment grant
        - changed group membership → adjust grants
  4. Apply the diff via Dagster+ GraphQL mutations.

The script is idempotent and safe to re-run. If interrupted partway
through, the next run picks up where it left off — each mutation is
independent.

Read the README for env vars + Cloud Run deployment steps.
"""

from typing import Dict, Set

import config
import dagster_plus_client as dagster
import google_directory_client as google


def reconcile() -> None:
    print("=== sync starting ===")
    config.warn_on_overlap()

    # 1. Desired state from Google Workspace (entitled users → set of deployment IDs).
    print("[1/4] Reading entitled users from Google Workspace…")
    desired: Dict[str, Set[int]] = google.list_all_entitled_users(config.ENTITLEMENTS)
    print(f"  Total entitled users: {len(desired)}")

    # 2. Current state from Dagster+ (existing users → set of deployment IDs).
    print("[2/4] Reading current grants from Dagster+…")
    current: Dict[str, Set[int]] = dagster.list_users_with_grants()
    print(f"  Total Dagster+ users with grants: {len(current)}")

    # 3. Compute diff.
    all_users = set(desired.keys()) | set(current.keys())
    grant_lookup = {
        e.deployment_id: e.grant for e in config.ENTITLEMENTS
    }

    additions = 0
    revocations = 0
    new_users = 0

    print("[3/4] Computing diff…")
    for email in sorted(all_users):
        desired_deps = desired.get(email, set())
        current_deps = current.get(email, set())

        if email not in current and desired_deps:
            # Brand-new user — needs to be added to the org first.
            new_users += 1

        for dep_id in desired_deps - current_deps:
            additions += 1
        for dep_id in current_deps - desired_deps:
            revocations += 1

    print(
        f"  Diff: {new_users} new users, {additions} new grants, "
        f"{revocations} revocations"
    )

    if additions == 0 and revocations == 0:
        print("[4/4] Nothing to do — Dagster+ is in sync with Google Workspace.")
        return

    # 4. Apply the diff.
    print("[4/4] Applying diff…")
    for email in sorted(all_users):
        desired_deps = desired.get(email, set())
        current_deps = current.get(email, set())

        # Ensure user is in the org if they need any grants.
        if desired_deps and email not in current:
            try:
                dagster.add_user_to_org(email)
            except Exception as e:
                print(f"  [error] addUserToOrganization({email}) failed: {e}")
                continue

        # Grant deployments they should have but don't yet.
        for dep_id in sorted(desired_deps - current_deps):
            grant = grant_lookup[dep_id]
            try:
                dagster.grant_deployment_access(email, dep_id, grant)
            except Exception as e:
                print(f"  [error] grant({email}, dep={dep_id}) failed: {e}")

        # Revoke deployments they used to have but no longer should.
        for dep_id in sorted(current_deps - desired_deps):
            try:
                dagster.revoke_deployment_access(email, dep_id)
            except Exception as e:
                print(f"  [error] revoke({email}, dep={dep_id}) failed: {e}")

    print("=== sync complete ===")


if __name__ == "__main__":
    reconcile()
