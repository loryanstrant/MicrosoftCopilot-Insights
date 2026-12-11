"""The API container's own health check, which reads its own /health endpoint."""
from __future__ import annotations

import urllib.error

from api import healthcheck


class _Response:
    def __init__(self, status: int) -> None:
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


def test_a_200_is_healthy(monkeypatch):
    monkeypatch.setattr(healthcheck.urllib.request, "urlopen", lambda *_a, **_k: _Response(200))
    ok, message = healthcheck.check()
    assert ok is True
    assert "200" in message


def test_a_503_is_unhealthy_and_does_not_raise(monkeypatch):
    """The app returns 503 when its database is unreachable. urlopen raises on
    that, and an unhandled exception would put a stack trace in the health log
    instead of a sentence."""

    def _raise(*_a, **_k):
        raise urllib.error.HTTPError("http://x/health", 503, "Service Unavailable", {}, None)

    monkeypatch.setattr(healthcheck.urllib.request, "urlopen", _raise)
    ok, message = healthcheck.check()
    assert ok is False
    assert "503" in message
    assert "Traceback" not in message


def test_an_app_that_is_not_listening_yet_is_unhealthy(monkeypatch):
    def _raise(*_a, **_k):
        raise ConnectionRefusedError("connection refused")

    monkeypatch.setattr(healthcheck.urllib.request, "urlopen", _raise)
    ok, message = healthcheck.check()
    assert ok is False
    assert "could not be reached" in message


def test_the_reason_never_leaks_connection_details(monkeypatch):
    """The health log is readable by anyone who can run `docker inspect`, and
    /health itself deliberately withholds the reason for a failure."""

    def _raise(*_a, **_k):
        raise OSError("password authentication failed for user cowork at 10.0.0.5")

    monkeypatch.setattr(healthcheck.urllib.request, "urlopen", _raise)
    _ok, message = healthcheck.check()
    assert "cowork" not in message and "10.0.0.5" not in message


def test_main_returns_the_exit_code_docker_reads(monkeypatch, capsys):
    monkeypatch.setattr(healthcheck, "check", lambda: (False, "The app answered 503."))
    assert healthcheck.main() == 1
    assert "503" in capsys.readouterr().out
    monkeypatch.setattr(healthcheck, "check", lambda: (True, "The app answered 200."))
    assert healthcheck.main() == 0
