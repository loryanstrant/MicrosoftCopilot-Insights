"""Create or update local password accounts, optionally with a reporting view.

For evaluating the product without Entra: one password account per experience,
each standing in for a directory user on the personal pages.

Usage:
    python -m scripts.local_account <username> [--role viewer|admin]
        [--view user|exec|org|none] [--persona <user id or UPN>]

    python -m scripts.local_account --from-env LOCAL_ACCOUNTS

The password is read from the LOCAL_ACCOUNT_PASSWORD environment variable or
prompted for (hidden). ``--from-env`` reads a JSON list from the named variable
instead, each entry ``{"username", "password", "role", "view", "persona"}``, so a
container job can set several accounts in one run without passwords on a
command line.

``--view user`` gives *Your coaching* only; ``exec`` adds the executive pages;
``org`` adds the organisation pages. ``--view none`` clears the view and
persona, so the account is back to what its role alone allows. Idempotent:
running it again updates the account.
"""
from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import os
import sys
from typing import Any

from sqlalchemy import or_, select

from shared.db import SessionLocal
from shared.migrate import upgrade_to_head
from shared.models import AppUser, EntraUser
from shared.security import hash_password

ROLES = ("viewer", "admin")
VIEWS = ("user", "exec", "org", "reader", "none")


def _check(spec: dict[str, Any]) -> dict[str, Any]:
    username = str(spec.get("username") or "").strip()
    password = str(spec.get("password") or "")
    role = str(spec.get("role") or "viewer")
    view = str(spec.get("view") or "none")
    persona = str(spec.get("persona") or "").strip() or None
    if not username:
        raise SystemExit("Each account needs a username.")
    if len(password) < 12:
        raise SystemExit(f"'{username}': the password must be at least 12 characters.")
    if role not in ROLES:
        raise SystemExit(f"'{username}': role must be one of {', '.join(ROLES)}.")
    if view not in VIEWS:
        raise SystemExit(f"'{username}': view must be one of {', '.join(VIEWS)}.")
    if view == "user" and not persona:
        raise SystemExit(f"'{username}': the user view needs --persona, or there is nothing to show.")
    return {"username": username, "password": password, "role": role, "view": view, "persona": persona}


async def apply(specs: list[dict[str, Any]]) -> None:
    checked = [_check(s) for s in specs]
    async with SessionLocal() as session:
        for s in checked:
            persona_id = None
            if s["view"] != "none" and s["persona"]:
                found = await session.scalar(
                    select(EntraUser.user_id).where(
                        or_(EntraUser.user_id == s["persona"], EntraUser.upn == s["persona"])
                    )
                )
                if found is None:
                    raise SystemExit(f"'{s['username']}': no directory user '{s['persona']}'.")
                persona_id = found
            account = await session.scalar(select(AppUser).where(AppUser.username == s["username"]))
            verb = "Updated"
            if account is None:
                account = AppUser(username=s["username"])
                session.add(account)
                verb = "Created"
            account.password_hash = hash_password(s["password"])
            account.role = s["role"]
            account.view_scope = None if s["view"] == "none" else s["view"]
            account.persona_user_id = persona_id
            print(f"{verb} '{s['username']}': role {s['role']}, view {s['view']}"
                  + (f", standing in for {persona_id}" if persona_id else ""))
        await session.commit()


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("username", nargs="?")
    p.add_argument("--role", default="viewer", choices=ROLES)
    p.add_argument("--view", default="none", choices=VIEWS)
    p.add_argument("--persona")
    p.add_argument("--from-env", metavar="VAR", help="read a JSON list of accounts from this variable")
    a = p.parse_args(argv)

    if a.from_env:
        raw = os.environ.get(a.from_env)
        if not raw:
            raise SystemExit(f"{a.from_env} is not set.")
        specs = json.loads(raw)
        if not isinstance(specs, list):
            raise SystemExit(f"{a.from_env} must hold a JSON list.")
    else:
        if not a.username:
            p.print_usage(sys.stderr)
            raise SystemExit(1)
        password = os.environ.get("LOCAL_ACCOUNT_PASSWORD") or getpass.getpass("Password: ")
        specs = [{"username": a.username, "password": password, "role": a.role,
                  "view": a.view, "persona": a.persona}]
    for s in specs:
        _check(s)
    upgrade_to_head()
    asyncio.run(apply(specs))


if __name__ == "__main__":
    main()
