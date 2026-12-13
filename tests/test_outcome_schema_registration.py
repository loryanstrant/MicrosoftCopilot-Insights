"""Schema creation must not depend on which routers pytest has collected."""
import subprocess
import sys
from pathlib import Path


def test_outcome_revisions_registered_before_router_import():
    # A fresh interpreter keeps earlier imports from masking late registration.
    subprocess.run(
        [sys.executable, "-c", """
from shared.db import Base
import shared.models

before = set(Base.metadata.tables)
import api.routers.outcomes

assert "outcome_target_revisions" in before
assert set(Base.metadata.tables) == before
"""],
        cwd=Path(__file__).resolve().parents[1],
        check=True,
    )
