"""The API container's own health check: ``python -m api.healthcheck``.

Asks the app the question a monitor would — ``GET /health``, which answers 200
only when the database is reachable — and turns the answer into the exit code
Docker reads.

Written as a module rather than a ``python -c`` one-liner in the Dockerfile so
the failure path can be tested, and so a database that is down produces one
plain sentence in the health log instead of a Python traceback: ``urlopen``
raises on 503, and an unhandled exception is a confusing way to report a
condition the app is deliberately telling us about.

Standard library only, and no import of the app itself — a health check must
still be able to answer when the thing that is broken is the app's own imports.
"""
from __future__ import annotations

import os
import sys
import urllib.error
import urllib.request

# The container always serves on 8000; the port is only configurable so a
# developer can run the check against a local app on another port.
DEFAULT_URL = f"http://127.0.0.1:{os.environ.get('API_HEALTH_PORT', '8000')}/health"
TIMEOUT_SECONDS = 8.0


def check(url: str = DEFAULT_URL, timeout: float = TIMEOUT_SECONDS) -> tuple[bool, str]:
    """Whether the API counts as healthy, and the sentence explaining why."""
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:  # noqa: S310
            status = response.status
    except urllib.error.HTTPError as exc:
        # 503 is the app saying its database is unreachable. It is an answer,
        # not a crash, so it gets a sentence rather than a stack trace.
        return False, f"The app answered {exc.code}; it is not ready to serve."
    except Exception as exc:  # noqa: BLE001 - any failure to reach it is unhealthy
        return False, f"The app could not be reached: {type(exc).__name__}."
    if status != 200:
        return False, f"The app answered {status}; it is not ready to serve."
    return True, "The app answered 200."


def main() -> int:
    ok, message = check()
    print(message)
    return 0 if ok else 1


if __name__ == "__main__":  # pragma: no cover - entry point
    sys.exit(main())
