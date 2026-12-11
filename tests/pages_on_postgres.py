"""Open every page against a real PostgreSQL and fail if any of them breaks.

**Why this exists.** The test suite runs against SQLite — ``tests/conftest.py``
forces it, so the suite needs no database server — and every deployment runs
PostgreSQL (``docker-compose.yml``). SQLite is the more forgiving of the two, so
a query it accepts can still be rejected outright by PostgreSQL, and nothing in
CI would say so. That is not hypothetical: the Usage page's "who wrote the
prompt" rollup grouped by a *rebuilt* ``coalesce`` expression, which SQLite
accepts and PostgreSQL refuses with *column must appear in the GROUP BY clause*.
Every test passed. The page returned 500 in any real deployment, and it was
found by the scale run, by accident, late.

**It needs no data.** PostgreSQL rejects SQL like that while planning the query,
before it looks at a single row, so running every page against empty tables
catches the whole class — a grouping that does not match the select list, a type
it will not compare, a function that takes different arguments there. What it
cannot catch is anything that depends on the *contents* of the database; the
scale run covers that, with a tenant in place.

Every filter is sent whether or not anything matches it, because an unsent
filter contributes no SQL and therefore proves nothing about the clause behind
it. The values are deliberately ordinary-looking and match nothing.

Run it (CI does this in its own job, with a PostgreSQL service):

    DATABASE_URL=postgresql+psycopg://user:pw@host:5432/db \\
        python tests/pages_on_postgres.py
"""
from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parent
# Run as a script rather than through pytest, so neither the project nor this
# directory is on the path yet. ``page_list.PAGES`` is the one list of what each
# page asks for, shared with the scale harness, and a second copy of it here
# would be a second thing to keep up to date.
for _path in (str(_ROOT), str(_HERE)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("RUN_MIGRATIONS_ON_STARTUP", "false")
os.environ.setdefault("ADMIN_USERNAME", "")
os.environ.setdefault("ADMIN_PASSWORD", "")
if not os.environ.get("FERNET_KEY"):
    from cryptography.fernet import Fernet

    os.environ["FERNET_KEY"] = Fernet.generate_key().decode()

from page_list import PAGES, page_request_url  # noqa: E402

#: Every slicer the filter bar can send (``frontend/src/filters``), with values
#: that match nothing. The point is the clause, not the result.
EVERY_FILTER = (
    "?date_from=2026-01-01&date_to=2026-12-31"
    "&user=nobody%40example.invalid&department=Nowhere&manager=nobody"
    "&country=AQ&kind=typed&app=No%20Such%20Copilot&include_excluded=true"
)

#: A person who does not exist, for the pages that take one in the path. They
#: must answer rather than fail: an empty page is a page, a 500 is not.
NOBODY = "00000000-0000-4000-8000-000000000000"

USERNAME = "postgres-page-check"


async def main() -> int:
    url = os.environ.get("DATABASE_URL", "")
    if not url.startswith("postgresql"):
        print(
            "DATABASE_URL is not a PostgreSQL database, so this check would "
            "prove nothing. Point it at one.\n"
            f"  it is currently: {url.split('://')[0] or '(unset)'}"
        )
        return 2

    import httpx

    import shared.models  # noqa: F401  (register every table)
    from api.auth import create_access_token
    from api.main import app
    from shared.db import Base, SessionLocal, engine
    from shared.models import AppUser
    from shared.security import hash_password

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with SessionLocal() as session:
        from sqlalchemy import delete

        # Deleted rather than reused, so running this twice against the same
        # database behaves the same as running it once.
        await session.execute(delete(AppUser).where(AppUser.username == USERNAME))
        session.add(
            AppUser(
                username=USERNAME,
                # Never signed into: the token below is signed directly.
                password_hash=hash_password(create_access_token("check", "viewer")),
                role="admin",
                view_scope="org",
                persona_user_id=NOBODY,
            )
        )
        await session.commit()

    token = create_access_token(USERNAME, "admin")
    broken: list[str] = []
    # This isolated check contains no tenant data; expose the exception rather
    # than reducing a failing dependency or SQL query to an unexplained 500.
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=True)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://postgres-page-check",
        headers={"Authorization": f"Bearer {token}"},
        timeout=120.0,
    ) as client:
        for filtered, query in ((False, ""), (True, EVERY_FILTER)):
            for page, paths in PAGES:
                failed: list[str] = []
                for path in paths:
                    url_ = page_request_url(path, filters=query, persona=NOBODY)
                    reply = await client.get(url_)
                    if reply.status_code >= 500:
                        failed.append(f"{url_} -> {reply.status_code}")
                where = "every filter" if filtered else "no filters"
                if failed:
                    broken += failed
                    print(f"  ○ {page} ({where}) BROKE: {failed[0]}")
                else:
                    print(f"  ● {page} ({where}) answered")

    print()
    if broken:
        print(
            f"{len(broken)} request(s) failed on PostgreSQL that the SQLite "
            "test suite cannot see:"
        )
        for note in broken:
            print(f"  {note}")
        return 1
    # A timestamp/day comparison can plan successfully and still drop the last
    # day's late run. Check populated Schedules boundaries on PostgreSQL too,
    # in a transaction that leaves no fixtures behind.
    from tests.test_schedule_dates import assert_boundaries

    async with SessionLocal() as session:
        await assert_boundaries(session)
        await session.rollback()
    print("Every page answered on PostgreSQL, with and without every filter.")
    print("Schedules kept the last day's late run and excluded the next midnight.")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
