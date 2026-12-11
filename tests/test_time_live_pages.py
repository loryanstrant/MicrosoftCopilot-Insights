"""The live page-timing driver's guards, which are the whole of what it promises.

``tests/scale/time_live_pages.py`` times the pages against a deployment that is
already running. Like ``time_pages_against.py``, its value is not that it can
measure — ``pages.measure_requests`` already could — but that it refuses to do
things nobody should do to a deployment, and refuses to produce a figure nobody
should quote. This is where those refusals are held to.

**No timing is asserted here, deliberately**, for the reason
``tests/scale/test_smoke.py`` gives at length: a timing assertion on a shared
machine fails for reasons that have nothing to do with the product.

Nothing here opens a socket. The client is a stand-in that records what it was
asked for, which is also how the "it only ever GETs" promise is checked: by
looking at every request the run made, rather than by reading the code and
believing it.
"""
from __future__ import annotations

import json
import re

import pytest

from tests.page_list import PAGES
from tests.scale import pages as apparatus
from tests.scale import time_live_pages as driver


class Reply:
    """Just enough of an httpx response for the driver and the apparatus."""

    def __init__(self, status_code: int = 200, body: object = None):
        self.status_code = status_code
        self._body = {} if body is None else body
        self.content = json.dumps(self._body, default=str).encode()

    def json(self) -> object:
        return self._body


class Sent:
    """Just enough of an httpx request for the driver's own request counter."""

    class Address:
        def __init__(self, path: str):
            self.path = path

    def __init__(self, method: str, url: str):
        self.method = method
        self.url = Sent.Address(url.split("?", 1)[0])


class FakeDeployment:
    """A deployment that answers instantly and remembers everything it was asked.

    Keyed on path prefix rather than on the exact URL, because the pages append
    a filter query string and the point of this stand-in is the method and the
    route, not the slicers.

    It stands in for ``httpx.AsyncClient`` as well as for the deployment, so it
    is an async context manager, it accepts the options the driver passes, and
    it calls the request hooks the driver installs. That last part matters: the
    driver counts its own non-GET requests through those hooks, and a stand-in
    that quietly skipped them would make the "it wrote nothing" line pass by
    never being tested.
    """

    def __init__(
        self, *, login: Reply | None = None, me: Reply | None = None, **options: object
    ):
        self.requests: list[tuple[str, str]] = []
        self.headers: dict[str, str] = {}
        self.options = options
        hooks = options.get("event_hooks") or {}
        self._hooks = list(hooks.get("request") or []) if isinstance(hooks, dict) else []
        self._login = login or Reply(200, {"access_token": "a-token", "role": "admin"})
        self._me = me or Reply(200, {"can_view_org": True})

    async def __aenter__(self) -> "FakeDeployment":
        return self

    async def __aexit__(self, *_: object) -> bool:
        return False

    async def _record(self, method: str, url: str) -> None:
        self.requests.append((method, url))
        for hook in self._hooks:
            await hook(Sent(method, url))

    async def post(self, url: str, **_: object) -> Reply:
        await self._record("POST", url)
        return self._login

    async def get(self, url: str) -> Reply:
        await self._record("GET", url)
        if url.startswith("/auth/me"):
            return self._me
        if url.startswith("/metrics/about"):
            return Reply(200, {"version": "0.1.0", "build_date": "2026-11-23",
                               "build_time": "01:13 UTC"})
        if url.startswith("/metrics/summary"):
            return Reply(200, {"tasks": 491, "prompts": 580, "people": 17,
                               "licensed": 22})
        if url.startswith("/metrics/usage/people"):
            return Reply(200, {"total": 17, "rows": [{"user_id": "u-1"}]})
        if url.startswith("/metrics/filters"):
            return Reply(200, {"departments": [{"name": "Rail"}],
                               "apps": [{"name": "Cowork"}]})
        return Reply(200, {"rows": []})


# --- it refuses to put a password on the wire in clear ------------------
def test_refuses_an_address_with_no_tls():
    with pytest.raises(driver.Refused) as refused:
        driver.check_base_url("http://copilot-insights.example")
    message = str(refused.value)
    # It says why, not just no.
    assert "password" in message and "clear" in message
    assert "https://" in message


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1"])
def test_allows_plain_http_to_the_loopback(host):
    """Nothing leaves the machine, so there is nothing to intercept."""
    assert driver.check_base_url(f"http://{host}:8000/") == f"http://{host}:8000"


def test_refuses_an_address_that_is_not_one():
    with pytest.raises(driver.Refused, match="Give the deployment"):
        driver.check_base_url("   ")
    with pytest.raises(driver.Refused, match="names no host"):
        driver.check_base_url("https://")
    with pytest.raises(driver.Refused, match="http:// or https://"):
        driver.check_base_url("postgresql+psycopg://host/scale")


def test_the_trailing_slash_goes_so_paths_are_not_doubled():
    assert driver.check_base_url("https://host/") == "https://host"


# --- it refuses to take the password as an argument ---------------------
def test_refuses_to_run_with_no_password():
    with pytest.raises(driver.Refused) as refused:
        driver.check_password("")
    message = str(refused.value)
    assert driver.PASSWORD_VARIABLE in message
    # The reason it is not an argument is part of the message, because a guard
    # whose message reads as fussiness gets worked around.
    assert "shell" in message and "process list" in message


@pytest.mark.parametrize(
    "typed", [["--password", "hunter2"], ["--password=hunter2"], ["--secret", "hunter2"]]
)
def test_the_password_is_not_a_command_line_argument(capsys, typed):
    """Pinned on the parser itself, not on the help text.

    An argument added later ``--password`` would be the whole of this guard
    undone, and it would look like a convenience.

    The refusal must also not quote what was typed. ``argparse.parse_args``
    would: its own message is ``unrecognized arguments: --password hunter2``, so
    the password somebody reached for a convenience with would land in the
    terminal scrollback and in any log that captures stderr — which is the leak
    this whole module exists to avoid, arrived at by a shorter route.
    """
    assert driver.main(["https://host", *typed]) == 2
    out, err = capsys.readouterr()
    assert "hunter2" not in out + err
    assert typed[0].split("=")[0] in err
    # And it says where the password does come from, so the person retries right.
    assert driver.PASSWORD_VARIABLE in err


def test_a_count_that_is_not_a_number_is_refused_without_quoting_it(capsys):
    """The same leak by the same route: ``type=int`` prints ``invalid int value: '...'``."""
    assert driver.main(["https://host", "--rounds", "hunter2"]) == 2
    out, err = capsys.readouterr()
    assert "hunter2" not in out + err
    assert "--rounds" in err
    assert driver.main(["https://host", "--rounds", "0"]) == 2
    assert "at least 1" in capsys.readouterr().err


# --- it refuses an account that cannot see the pages --------------------
async def test_refuses_an_account_without_the_organisation_view():
    client = FakeDeployment(me=Reply(200, {"can_view_org": False}))
    with pytest.raises(driver.Refused) as refused:
        await driver.check_can_see_pages(client, "reader.demo")
    message = str(refused.value)
    assert "reader.demo" in message
    # It says what the table would otherwise look like, which is the trap.
    assert "403" in message


async def test_accepts_an_account_with_the_organisation_view():
    client = FakeDeployment()
    await driver.check_can_see_pages(client, "admin")
    assert client.requests == [("GET", "/auth/me")]


# --- signing in ---------------------------------------------------------
async def test_a_wrong_password_says_that_failures_are_counted():
    """The product throttles failed sign-ins, so a blind retry loop locks the account."""
    client = FakeDeployment(login=Reply(401, {"detail": "Incorrect username or password"}))
    with pytest.raises(driver.Refused) as refused:
        await driver.sign_in(client, "admin", "wrong")
    message = str(refused.value)
    assert "401" in message
    assert "five" in message.lower()


async def test_a_throttled_sign_in_is_named_as_the_product_working():
    client = FakeDeployment(login=Reply(429, {"detail": "Too many failed sign-ins."}))
    with pytest.raises(driver.Refused) as refused:
        await driver.sign_in(client, "admin", "whatever")
    message = str(refused.value)
    assert "throttling" in message
    assert "not a fault" in message


async def test_a_sign_in_with_no_token_is_refused_rather_than_measured():
    client = FakeDeployment(login=Reply(200, {"username": "admin"}))
    with pytest.raises(driver.Refused, match="no token came back"):
        await driver.sign_in(client, "admin", "right")


async def test_the_token_is_returned_and_never_printed(capsys):
    client = FakeDeployment()
    token = await driver.sign_in(client, "admin", "right")
    assert token == "a-token"
    assert "a-token" not in capsys.readouterr().out


# --- what it asks the deployment ----------------------------------------
async def test_it_reads_what_the_deployment_is_running_and_holding():
    client = FakeDeployment()
    facts = await driver.read_facts(client, rounds=3, window_days=30)
    assert (facts.version, facts.build_date) == ("0.1.0", "2026-11-23")
    assert facts.conversations == 491 and facts.prompts == 580
    assert facts.active_people == 17 and facts.licensed_people == 22
    assert facts.notes == []


async def test_an_empty_deployment_is_measured_but_says_so():
    """An empty report answers quickly and truthfully, and reads like a fast product."""

    class Empty(FakeDeployment):
        async def get(self, url: str) -> Reply:
            if url.startswith("/metrics/summary"):
                self.requests.append(("GET", url))
                return Reply(200, {"tasks": 0})
            return await super().get(url)

    facts = await driver.read_facts(Empty(), rounds=3, window_days=30)
    assert facts.notes and "empty report" in facts.notes[0]


async def test_the_person_and_the_slicers_come_from_the_deployment():
    """Not hard-coded: the narrowed pass must narrow to something that exists."""
    client = FakeDeployment()
    assert await driver.choose_persona(client) == "u-1"
    assert await driver.choose_filters(client) == ("Rail", "Cowork")


# --- the promise that it writes nothing ---------------------------------
def test_a_whole_run_makes_one_post_and_everything_else_is_a_get(
    monkeypatch, tmp_path, capsys
):
    """Driven through ``main`` rather than by replaying the calls it makes.

    Replaying them would check the sequence this test knows about, which is the
    sequence that is already fine. A request added inside ``_main`` later — a
    POST to warm something, a HEAD to check something — is exactly what this
    has to catch, and it would be invisible to a hand-written replay.

    Synchronous on purpose: ``main`` calls ``asyncio.run`` itself, and that
    cannot be done from inside a running loop.
    """
    import httpx

    made: list[FakeDeployment] = []

    def fake_client(**options: object) -> FakeDeployment:
        client = FakeDeployment(**options)
        made.append(client)
        return client

    monkeypatch.setattr(httpx, "AsyncClient", fake_client)
    monkeypatch.setenv(driver.PASSWORD_VARIABLE, "a-password")
    written_to = tmp_path / "live-page-timings.json"
    code = driver.main(
        ["https://host", "--rounds", "1", "--json", str(written_to)]
    )
    assert code == 0
    client = made[0]
    assert [(method, url) for method, url in client.requests if method != "GET"] == [
        ("POST", "/auth/login")
    ]
    # The run counted its own requests, rather than the report asserting it.
    out = capsys.readouterr().out
    assert "nothing — one sign-in POST, every other request a GET" in out
    assert json.loads(written_to.read_text())["measured"]["wrote_nothing"] is True
    assert "a-password" not in out


def test_the_report_will_not_claim_it_wrote_nothing_when_something_else_posted(
    monkeypatch, tmp_path, capsys
):
    """The counting is the point: a driver that posts twice must say so."""
    import httpx

    class Chatty(FakeDeployment):
        async def get(self, url: str) -> Reply:
            if url.startswith("/metrics/filters"):
                await self._record("POST", "/metrics/collect")
            return await super().get(url)

    monkeypatch.setattr(httpx, "AsyncClient", lambda **options: Chatty(**options))
    monkeypatch.setenv(driver.PASSWORD_VARIABLE, "a-password")
    written_to = tmp_path / "t.json"
    assert driver.main(["https://host", "--rounds", "1", "--json", str(written_to)]) == 0
    out = capsys.readouterr().out
    assert "not proven" in out
    assert "POST /metrics/collect" in out
    assert json.loads(written_to.read_text())["measured"]["wrote_nothing"] is False


async def test_it_opens_every_page_twice_over_and_fills_in_the_person():
    client = FakeDeployment()
    timings = await driver.time_live_pages(
        client, persona_user_id="u-1", window_days=30, rounds=1, query="?app=Cowork"
    )
    assert len(timings) == 2 * len(PAGES)
    assert {t.filtered for t in timings} == {False, True}
    opened = [url for method, url in client.requests if method == "GET"]
    # The one page that is about somebody in particular got a real person.
    assert "/metrics/personal/u-1/analysis" in opened
    assert "/metrics/coaching-pairs?group_by=department&metric=prompts" in opened
    assert "/metrics/coaching-pairs?group_by=department&metric=prompts&app=Cowork" in opened
    assert "{persona}" not in "".join(opened)
    assert "{filters}" not in "".join(opened)


async def test_the_batching_is_the_apparatus_batching_not_a_second_copy():
    """A page whose request order changes must change in one place.

    The page list was moved out of ``pages.py`` precisely because a second copy
    is a second thing nobody updates, and the Usage page's PostgreSQL failure
    survived a green build that way.
    """
    usage = dict(PAGES)["Usage"]
    assert apparatus.request_batches(
        "Usage", [p.format(filters="", persona="u-1") for p in usage]
    ) == [["/metrics/usage/detail", "/metrics/usage/detail/options"]]
    # The report gets the app filter; the picker still offers the other apps.
    assert apparatus.request_batches(
        "Usage", [p.format(filters="?app=Cowork", persona="u-1") for p in usage]
    ) == [["/metrics/usage/detail?app=Cowork", "/metrics/usage/detail/options"]]


async def test_a_page_that_answers_with_an_error_is_recorded_not_raised():
    """One broken page must not hide every figure behind it."""

    class Broken(FakeDeployment):
        async def get(self, url: str) -> Reply:
            self.requests.append(("GET", url))
            if url.startswith("/metrics/where-used"):
                return Reply(500, {"detail": "boom"})
            return Reply(200, {"rows": []})

    timings = await driver.time_live_pages(
        Broken(), persona_user_id="u-1", window_days=30, rounds=1, query=""
    )
    broken = [t for t in timings if t.errors]
    assert broken and all("500" in t.errors[0] for t in broken)
    assert len(timings) == 2 * len(PAGES)


# --- the facts beside the figures ---------------------------------------
def test_the_facts_block_says_these_are_not_the_asgi_figures():
    """The one thing a reader must not do with these is put them in that column."""
    block = "\n".join(
        driver.Measured(deployment="https://host", rounds=3, window_days=30).lines()
    )
    assert "comparable with ASGI" in block
    assert "not comparable" in block
    assert "docs/scale-results.md" in block
    # Shapes and words, never colour alone (docs/ux.md).
    assert "○" in block


def test_the_facts_block_says_whether_it_wrote_and_how_many_rounds():
    quiet = driver.Measured(
        rounds=1, window_days=30, version="0.1.0", wrote_nothing=True
    )
    block = "\n".join(quiet.lines())
    assert "nothing — one sign-in POST, every other request a GET" in block
    assert "●" in block
    # Unmeasured is "not proven", never the promise: the figure is only claimed
    # by a run that counted its own requests.
    unproven = "\n".join(driver.Measured(rounds=1, window_days=30).lines())
    assert "not proven" in unproven
    assert "one sign-in POST" not in unproven
    assert "worst round, not an interpolation" in block
    many = "\n".join(driver.Measured(rounds=30, window_days=30).lines())
    assert "worst round" not in many


def test_the_facts_block_says_when_it_had_nothing_to_narrow_to():
    narrowed = driver.Measured(
        rounds=1, window_days=30, department_filtered="Rail", app_filtered="Cowork"
    )
    assert "department 'Rail'" in "\n".join(narrowed.lines())
    bare = "\n".join(driver.Measured(rounds=1, window_days=30).lines())
    assert "no department or app to narrow to" in bare


def test_every_facts_line_puts_its_value_in_the_same_column():
    """One ragged row makes the block hard to read down, which is the point of it."""
    facts = driver.Measured(
        deployment="https://host",
        username="admin",
        version="0.1.0",
        build_date="2026-11-23",
        build_time="01:13 UTC",
        commit="abc1234",
        rounds=3,
        window_days=30,
        department_filtered="Rail",
        app_filtered="Cowork",
    )
    starts = set()
    for line in facts.lines():
        split = re.match(r"( +\S.*?)( {2,})\S", line)
        assert split is not None, f"no label/value split in {line!r}"
        starts.add(len(split.group(1)) + len(split.group(2)))
    assert len(starts) == 1, f"values start at differing columns: {sorted(starts)}"


def test_the_json_carries_the_warning_and_the_shared_page_shape():
    """The point of the JSON is comparison, so the shape must match the other drivers."""
    timing = apparatus.PageTiming(page="Usage", filtered=False, rounds=2)
    timing.seconds = [1.0, 2.0]
    timing.wall_seconds = [0.5, 0.75]
    written = json.loads(
        driver.as_json([timing], driver.Measured(conversations=491, rounds=2))
    )
    assert written["measured"]["conversations"] == 491
    assert written["measured_over"] == "http"
    # The warning travels with the figures rather than only with the terminal
    # output, because the file outlives the terminal.
    assert "not comparable" in written["not_comparable_with_asgi"]
    assert written["pages"] == apparatus.page_figures([timing])
    assert written["targets"] == {"seconds": 3.0, "your_coaching_seconds": 1.0}


def test_the_shared_page_shape_is_one_function_for_every_driver():
    """Every driver emits the same keys, so one wave's figures can be diffed against another's.

    Asserted on what the function produces rather than on object identity:
    ``run.py`` is importable as a script, so it reaches its neighbours by bare
    name (``from pages import …``) while everything else imports
    ``tests.scale.pages``, and Python holds those as two module objects over one
    file. That is long-standing and harmless — there is still one definition —
    but it means ``is`` would be false while the shape is identical, which is
    the thing that actually has to hold.
    """
    from tests.scale import run

    assert run.page_figures.__module__.endswith("pages")
    timing = apparatus.PageTiming(page="Usage", filtered=False, rounds=1)
    timing.wall_seconds = [0.5]
    assert run.page_figures([timing]) == apparatus.page_figures([timing])


def test_the_verdict_comes_first_and_names_the_target_that_was_missed():
    slow = apparatus.PageTiming(page="Where it's used", filtered=False, rounds=1)
    slow.wall_seconds = [4.2]
    fast = apparatus.PageTiming(page="Licences", filtered=False, rounds=1)
    fast.wall_seconds = [0.2]
    text = driver.summary([slow, fast], driver.Measured(rounds=1, window_days=30))
    assert text.splitlines()[0] == "1 of 2 page passes are over target."
    assert "OVER 3s" in text
    nothing = driver.summary([], driver.Measured(rounds=1, window_days=30))
    assert nothing.splitlines()[0] == "Nothing was timed."
