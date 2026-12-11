"""The worker's proof that it is still alive, for Docker's health check.

The worker has no HTTP port, so there is nothing to probe from outside: a
scheduler that has stopped firing looks exactly like one that is simply idle
between daily runs, and the container reports "Up" either way.

So the scheduler writes a file every time its supervisor tick runs (every few
minutes, whether or not a collection is due), and the health check fails when
that file goes stale. ``python -m worker.heartbeat`` is that check.

Standard library only, and deliberately no import of ``worker.main`` or
``shared.config``: the health check must still be able to report a stale
heartbeat when the thing that made configuration unreadable is the fault.
"""
from __future__ import annotations

import logging
import os
import sys
import time
from pathlib import Path

logger = logging.getLogger("worker.heartbeat")

# /tmp, because the image runs as an unprivileged user with no writable home
# and the file is worthless after a restart anyway. WORKER_HEARTBEAT_FILE moves
# it for a deployment that mounts /tmp read-only.
FALLBACK_PATH = "/tmp/worker-heartbeat"

# Three missed ticks before the container is called unhealthy. The supervisor
# runs every five minutes, so one slow tick — a database that took a while to
# answer — is not a failure; a quarter of an hour of silence is.
MAX_AGE_SECONDS = 15 * 60


def heartbeat_path() -> Path:
    """Where the heartbeat lives. Read per call, not at import, so the writer
    and the health check agree even when the environment is set late."""
    return Path(os.environ.get("WORKER_HEARTBEAT_FILE") or FALLBACK_PATH)


def touch(path: Path | None = None) -> None:
    """Record that the scheduler loop is still running.

    A write failure is logged and swallowed: a full or read-only ``/tmp`` would
    make the container unhealthy on its own, which is honest, but it must never
    take down a worker that is otherwise collecting happily.
    """
    target = path or heartbeat_path()
    try:
        target.write_text(f"{time.time():.0f}\n", encoding="utf-8")
    except OSError as exc:  # pragma: no cover - defensive
        logger.warning("Could not write the heartbeat file %s: %s", target, exc)


def age_seconds(path: Path | None = None, now: float | None = None) -> float | None:
    """Seconds since the heartbeat was last written, or None if there isn't one."""
    try:
        written = (path or heartbeat_path()).stat().st_mtime
    except OSError:
        return None
    return (now if now is not None else time.time()) - written


def check(
    path: Path | None = None,
    now: float | None = None,
    max_age: float = MAX_AGE_SECONDS,
) -> tuple[bool, str]:
    """Whether the worker counts as healthy, and the sentence explaining why."""
    age = age_seconds(path, now)
    if age is None:
        return False, "The worker has not written a heartbeat yet."
    if age > max_age:
        return False, f"The worker last ran {age:.0f}s ago, which is too long."
    return True, f"The worker ran {age:.0f}s ago."


def main() -> int:
    ok, message = check()
    print(message)
    return 0 if ok else 1


if __name__ == "__main__":  # pragma: no cover - entry point
    sys.exit(main())
