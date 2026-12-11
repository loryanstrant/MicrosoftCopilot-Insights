"""Verify scale setup on the throwaway PostgreSQL CI database, without pytest.

pytest's conftest deliberately forces SQLite. This separate script runs after
all other PostgreSQL gates: assert_setup resets the entire scratch schema.
Never point this at an existing deployment database.
"""
from __future__ import annotations
import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("RUN_MIGRATIONS_ON_STARTUP", "false")


async def main():
    if not os.environ.get("DATABASE_URL", "").startswith("postgresql"):
        print("This check needs a throwaway PostgreSQL database; no setup was run.")
        return 2
    from shared.db import engine
    from tests.test_scale_database import EXPECTED, assert_setup, indexes
    try:
        await assert_setup(engine)
        names = set(await indexes(engine)) & EXPECTED
        print("Scale setup created and retained the real database indexes:")
        for name in sorted(names):
            print(f"  ● Present: {name}")
        return 0
    finally:
        await engine.dispose()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
