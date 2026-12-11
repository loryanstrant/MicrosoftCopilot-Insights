"""The worker's heartbeat, which is what its container health check reads."""
from __future__ import annotations

import time
from pathlib import Path

from worker import heartbeat


def test_no_heartbeat_is_unhealthy(tmp_path: Path):
    path = tmp_path / "beat"
    ok, message = heartbeat.check(path)
    assert ok is False
    assert "not written a heartbeat" in message


def test_a_fresh_heartbeat_is_healthy(tmp_path: Path):
    path = tmp_path / "beat"
    heartbeat.touch(path)
    ok, _ = heartbeat.check(path)
    assert ok is True


def test_a_stale_heartbeat_is_unhealthy(tmp_path: Path):
    path = tmp_path / "beat"
    heartbeat.touch(path)
    # A quarter of an hour of silence, plus a minute: three missed supervisor
    # ticks, which is the point at which the container is called unhealthy.
    later = time.time() + heartbeat.MAX_AGE_SECONDS + 60
    ok, message = heartbeat.check(path, now=later)
    assert ok is False
    assert "too long" in message


def test_two_missed_ticks_are_not_a_failure(tmp_path: Path):
    """Three missed ticks is the documented threshold, so two must pass. One
    slow database read, or two, must not take the container down."""
    path = tmp_path / "beat"
    heartbeat.touch(path)
    ok, _ = heartbeat.check(path, now=time.time() + 13 * 60)
    assert ok is True


def test_the_path_comes_from_the_environment(monkeypatch, tmp_path: Path):
    """So a deployment that cannot write /tmp can point it somewhere else, and
    the writer and the check still agree on where it is."""
    monkeypatch.setenv("WORKER_HEARTBEAT_FILE", str(tmp_path / "elsewhere"))
    heartbeat.touch()
    assert (tmp_path / "elsewhere").exists()
    ok, _ = heartbeat.check()
    assert ok is True


def test_the_supervisor_tick_writes_it(tmp_path: Path, monkeypatch):
    """The heartbeat is only worth reading because the scheduler writes it."""
    import asyncio

    import worker.main as worker_main

    path = tmp_path / "beat"
    monkeypatch.setenv("WORKER_HEARTBEAT_FILE", str(path))
    monkeypatch.setattr(worker_main, "load_interval_hours", _returning(24))

    scheduler = _FakeScheduler()
    monkeypatch.setattr(worker_main, "AsyncIOScheduler", lambda **_: scheduler)

    # main() blocks for ever once started, so run it long enough to get through
    # the first supervisor tick and then stop it.
    async def run() -> None:
        task = asyncio.ensure_future(worker_main.main())
        for _ in range(50):
            await asyncio.sleep(0)
            if path.exists():
                break
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    asyncio.run(run())
    assert path.exists()
    ok, _ = heartbeat.check(path)
    assert ok is True


def _returning(value):
    async def _inner(*_args, **_kwargs):
        return value

    return _inner


class _FakeScheduler:
    def __init__(self) -> None:
        self.jobs: list[str] = []

    def start(self) -> None:
        pass

    def add_job(self, _func, _trigger, *, id: str, **_kwargs) -> None:  # noqa: A002
        self.jobs.append(id)

    def get_job(self, _id):
        return None

    def shutdown(self, **_kwargs) -> None:
        pass
