"""Keeping the local administrator's reporting access when the demo data goes.

Two things retire the demo persona binding — *Clear demo data*
(:func:`scripts.seed_demo.clear`, behind ``POST /admin/clear-demo``) and a
successful collection run (:mod:`worker.ingest`) — and both of them take away
the only reason a local password account could open the organisation pages.
This is the one step they share, so it lives here rather than in either of them.

Why ``shared/`` and not ``api/auth.py`` beside the rule it protects: the worker
has to call it too, and it must not import the API to do so. ``api`` already
imports ``worker.ingest`` (``api/routers/admin.py``), so an import the other way
would close a cycle, and it would drag FastAPI and the JWT layer into a process
that has no web server in it. Everything here depends on ``shared.models``
alone, which ``api``, ``worker`` and ``scripts`` all import already.

Nothing in this module changes what anyone is *allowed* to see: it writes down
an access that is already in effect, in the moment the thing holding it up is
removed. The security rules themselves stay in :mod:`api.auth`, untouched.
"""
from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from shared.models import AppUser

logger = logging.getLogger("shared.demo_access")

# The organisation view, in the vocabulary of ``app_users.view_scope``: the same
# word ``scripts/local_account.py --view org`` writes and ``api.auth.LOCAL_VIEWS``
# recognises. Spelled out here rather than imported from either, because this
# module is below both of them.
ORG_VIEW = "org"


async def keep_local_admin_view(session: AsyncSession) -> list[str]:
    """Hand the organisation view to every local admin that has no view of its own.

    Call this immediately **before** the demo persona binding is cleared, in the
    caller's own transaction — nothing here commits, so the change lands with
    whatever else that caller is doing or is rolled back with it.

    Why it has to happen at all: while the binding is set,
    :func:`api.auth._demo_admin` lets a local password account with the admin
    role see every reporting page. Clear the binding and that account has
    nothing left. A local account carries no Entra object ID, so
    :func:`api.auth._in_group` can never admit it to an access group however the
    groups are configured, and there is no screen in the product that can hand
    the access back — only a shell command on the server. Removing the demo data
    is meant to remove fictional rows, not to lock the only administrator out of
    the product with no screen that can let them back in.

    So the access that was in effect a moment ago is written down as the
    account's own: ``view_scope = "org"``, exactly what
    ``python -m scripts.local_account <name> --role admin --view org`` writes.
    This preserves what was already allowed and grants nothing new. An account
    that could *not* see those pages a moment ago still cannot: a local viewer
    is not an administrator, and an Entra sign-in has no ``app_users`` row at
    all, so neither is matched here.

    An admin account that already carries an explicit ``view_scope`` is left
    exactly as it is, whatever that value says. Somebody chose it deliberately,
    and it is not this function's business to widen or narrow it — only the
    accounts that were relying on the demo binding need anything.

    Returns the usernames changed, in sorted order, so the caller can report
    what it did in the stats or response it was already returning.
    """
    accounts = list(
        await session.scalars(
            select(AppUser).where(
                AppUser.role == "admin",
                # NULL only, which is what every real install has: ``app_users``
                # rows are written by ``scripts/local_account.py`` and the
                # first-run seed, and both store a view as NULL or as one of the
                # view words. Anything else in this column was put there on
                # purpose and is left alone.
                AppUser.view_scope.is_(None),
            )
        )
    )
    for account in accounts:
        account.view_scope = ORG_VIEW
    names = sorted(a.username for a in accounts)
    if names:
        logger.info(
            "Demo persona binding is going; keeping the organisation view for "
            "%d local admin account(s).",
            len(names),
        )
    return names
