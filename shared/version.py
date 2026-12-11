"""Version and immutable image build information shown on About."""
from __future__ import annotations

import json
import os
from pathlib import Path

APP_VERSION = "0.1.1"
BUILD_INFO_PATH = Path(__file__).with_name("build.json")


def build_metadata(path: Path = BUILD_INFO_PATH) -> dict[str, str | None]:
    """Prefer baked metadata; runtime variables are only for unbaked local builds."""
    try:
        data = json.loads(path.read_text())
    except FileNotFoundError:
        data = {"date": os.environ.get("BUILD_DATE"), "time": os.environ.get("BUILD_TIME")}
    except (OSError, ValueError):
        # A damaged image must not quietly publish an unrelated runtime date.
        data = {}
    if not isinstance(data, dict):
        data = {}
    return {key: value.strip() or None if isinstance(value, str) else None
            for key in ("date", "time") for value in [data.get(key)]}


_BUILD = build_metadata()
BUILD_DATE = _BUILD["date"]
BUILD_TIME = _BUILD["time"]
