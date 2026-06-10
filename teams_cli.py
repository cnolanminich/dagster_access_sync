"""teams_cli.py — let engineering managers manage Dagster+ teams by hand.

A thin, human-friendly CLI over the verified team mutations. Membership is
keyed by EMAIL here (the tool resolves email → userId for you); the eng
manager never has to know Dagster's internal user IDs.

Auth: set DAGSTER_CLOUD_ORGANIZATION + DAGSTER_CLOUD_API_TOKEN (an Org-Admin
service-user token). Teams are Enterprise-only.

Usage:
    python teams_cli.py list
    python teams_cli.py members "Platform Engineering"
    python teams_cli.py add    alice@example.com "Platform Engineering"
    python teams_cli.py remove  bob@example.com  "Platform Engineering"
    python teams_cli.py create "Data Science"
    python teams_cli.py grant  "Platform Engineering" 101 LAUNCHER

`add` will invite the user to the org first if they aren't a member yet.
All commands are idempotent and print exactly what they change.
"""

import argparse
import sys

import dagster_plus_client as dagster
import dagster_plus_teams as teams


def _resolve_team(name: str):
    team = teams.get_team_by_name(name)
    if team is None:
        sys.exit(f"error: no team named {name!r}. Run `list` to see teams, or `create` it first.")
    return team


def cmd_list(_args) -> None:
    all_teams = teams.list_teams()
    if not all_teams:
        print("No teams in this organization.")
        return
    print(f"{'TEAM':<40} MEMBERS")
    for t in sorted(all_teams, key=lambda x: x.name.lower()):
        print(f"{t.name:<40} {len(t.member_ids)}")


def cmd_members(args) -> None:
    team = _resolve_team(args.team)
    id_to_email = {uid: e for e, uid in dagster.list_user_ids_by_email().items()}
    if not team.member_ids:
        print(f"{team.name}: no members.")
        return
    print(f"{team.name} ({len(team.member_ids)} members):")
    for uid in sorted(team.member_ids):
        print(f"  - {id_to_email.get(uid, f'<userId {uid}, not in org map>')}")


def cmd_add(args) -> None:
    email = args.email.lower()
    team = _resolve_team(args.team)

    email_to_id = dagster.list_user_ids_by_email()
    if email not in email_to_id:
        print(f"{email} is not in the org yet — inviting…")
        dagster.add_user_to_org(email)
        email_to_id = dagster.list_user_ids_by_email()

    user_id = email_to_id.get(email)
    if user_id is None:
        sys.exit(f"error: {email} was invited but has no userId yet. Re-run in a moment.")

    if user_id in team.member_ids:
        print(f"{email} is already on {team.name}. Nothing to do.")
        return

    teams.add_member(team.id, user_id)
    print(f"✓ added {email} to {team.name}")


def cmd_remove(args) -> None:
    email = args.email.lower()
    team = _resolve_team(args.team)

    user_id = dagster.list_user_ids_by_email().get(email)
    if user_id is None:
        sys.exit(f"error: {email} is not a user in this org.")
    if user_id not in team.member_ids:
        print(f"{email} is not on {team.name}. Nothing to do.")
        return

    teams.remove_member(team.id, user_id)
    print(f"✓ removed {email} from {team.name}")


def cmd_create(args) -> None:
    team = teams.ensure_team(args.name)
    print(f"✓ team ready: {team.name} (id={team.id})")


def cmd_grant(args) -> None:
    team = _resolve_team(args.team)
    teams.set_team_deployment_permission(team.id, args.grant, args.deployment_id)
    print(f"✓ granted {args.grant} on deployment {args.deployment_id} to {team.name}")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="teams_cli", description="Manage Dagster+ teams by email.")
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("list", help="list all teams and member counts").set_defaults(func=cmd_list)

    m = sub.add_parser("members", help="list members of a team")
    m.add_argument("team")
    m.set_defaults(func=cmd_members)

    a = sub.add_parser("add", help="add a person (by email) to a team")
    a.add_argument("email")
    a.add_argument("team")
    a.set_defaults(func=cmd_add)

    r = sub.add_parser("remove", help="remove a person (by email) from a team")
    r.add_argument("email")
    r.add_argument("team")
    r.set_defaults(func=cmd_remove)

    c = sub.add_parser("create", help="create a team (idempotent)")
    c.add_argument("name")
    c.set_defaults(func=cmd_create)

    g = sub.add_parser("grant", help="grant a team a deployment-scoped permission")
    g.add_argument("team")
    g.add_argument("deployment_id", type=int)
    g.add_argument("grant", help="VIEWER | LAUNCHER | EDITOR | ADMIN | CATALOG_VIEWER")
    g.set_defaults(func=cmd_grant)

    return p


def main() -> None:
    args = build_parser().parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
