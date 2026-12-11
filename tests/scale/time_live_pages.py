"""Time every page against a deployment that is already running.

``time_pages_against.py`` is the right tool for a database somebody filled and
the wrong one for a deployment: it reaches the pages through an in-process ASGI
transport, and to do that it needs a ``scale-timing`` account in the database it
measures. Creating one on a live deployment is a write to production, so that
driver refuses — correctly — and a deployment's own page figures went unmeasured
as a result.

**This is the deployment half, committed for the same reason the other one was.**
It signs in over HTTP like a person does, replays the same request batches the
shipped frontend fires (``tests.scale.pages.request_batches``), over the same
page list (``tests.page_list.PAGES``), with the same two filter passes, the same
median-and-worst-of-N arithmetic, the same 3-second target and the same
1-second target for *Your coaching*, and prints the same table
(``tests.scale.pages.report``). What changes is where the time goes: these
figures include TLS, the reverse proxy, the network between here and the host,
and the real uvicorn worker. They are therefore **not comparable** with the ASGI
figures in ``docs/scale-results.md``, and the report says so rather than leaving
a reader to notice.

    LIVE_PASSWORD=... python tests/scale/time_live_pages.py https://host --username admin

What it refuses to do, and why each refusal exists rather than a warning:

* **It never writes.** The only non-GET request it makes in the whole run is the
  sign-in POST, and every page request is a GET of a reporting route. There is
  no seeding, no migration and no apparatus account: that is the whole reason
  this exists next to the other driver rather than as a flag on it.
* **It refuses to send a password in clear.** Anything but ``https://`` is
  refused unless the host is the loopback, because the first thing this does
  with the password is put it in a request body.
* **It refuses to take the password as an argument.** It comes from
  ``LIVE_PASSWORD`` in the environment, so it is not in the shell history and
  not in the process list of a shared host. An argument it does not recognise is
  refused **by name only**: argparse's own message is ``unrecognized arguments:
  --password hunter2``, value included, so somebody reaching for the convenience
  that does not exist would have put the password in the terminal scrollback and
  in every log that captures stderr — the same leak by a shorter route.
* **It refuses an account that cannot see the organisation pages.** Most of the
  page list is behind that gate, so a viewer-scoped account would produce a
  table of 403s that still reads like a set of timings.

One consequence of signing in rather than minting a token: the product throttles
failed sign-ins (five per username and address in fifteen minutes). Get the
password wrong a handful of times and the next run is refused by the product
itself, which is the throttle working.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

# Importable both as a script and under pytest, the same way ``run.py`` is.
_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parent.parent
for _path in (str(_ROOT), str(_HERE)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

#: Where the password is read from. Named here rather than inline so the error
#: message, the help text and the test all say the same word.
PASSWORD_VARIABLE = "LIVE_PASSWORD"

#: Hosts a password may be sent to without TLS, because nothing leaves the
#: machine. Anything else must be https.
LOOPBACK = {"localhost", "127.0.0.1", "::1", "[::1]"}

#: Restated here only so the saved JSON records what the verdicts meant;
#: ``pages.report`` owns the arithmetic.
TARGET_SECONDS = 3.0
COACHING_TARGET_SECONDS = 1.0

#: Travels with every saved figure. These numbers are not the ASGI numbers and
#: must never be put in the same column as them.
NOT_COMPARABLE = (
    "Measured over the network against a running deployment, so these include "
    "TLS, the reverse proxy and the hop between the measuring machine and the "
    "host. The figures in docs/scale-results.md taken with "
    "tests/scale/time_pages_against.py are in-process ASGI timings with none of "
    "that in them. The two are not comparable and must not be put in one column."
)


class Refused(RuntimeError):
    """This deployment must not be measured, and the message says what to do."""


def check_base_url(url: str) -> str:
    """Refuse a URL a password must not be sent to; return it without a trailing slash."""
    url = (url or "").strip()
    if not url:
        raise Refused(
            "Give the deployment to measure.\n"
            "  LIVE_PASSWORD=... python tests/scale/time_live_pages.py "
            "https://host --username admin"
        )
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise Refused(
            f"Refusing to measure {parts.scheme or 'a URL with no scheme'!r}: give an "
            "http:// or https:// address."
        )
    if not parts.netloc:
        raise Refused(f"Refusing {url!r}: it names no host.")
    if parts.scheme != "https" and (parts.hostname or "") not in LOOPBACK:
        raise Refused(
            f"Refusing to sign in to {url} without TLS.\n"
            "  The first thing this does with the password is put it in a request body, "
            "so an\n"
            "  http:// address would put it on the wire in clear. Use https://, or the "
            "loopback\n"
            "  if you are measuring a deployment on this machine."
        )
    return url.rstrip("/")


def check_password(value: str | None) -> str:
    """Refuse to run with no password; never accept one as an argument."""
    if not (value or "").strip():
        raise Refused(
            f"Set {PASSWORD_VARIABLE} to the password for the account you are measuring "
            "as.\n"
            "  It is deliberately not a command-line argument: that would put it in the "
            "shell\n"
            "  history and in the process list of whatever host this runs on."
        )
    return value


#: Stands in for anything on the command line that was not recognised as an
#: option name, because an unrecognised option's value is the likeliest place a
#: password ends up by mistake.
VALUE_WITHHELD = "<value not shown>"


def check_unknown(extras: list[str]) -> None:
    """Refuse arguments this tool does not take, naming them without their values.

    ``parse_args`` would do this refusing itself, and its message is
    ``unrecognized arguments: --password hunter2`` — the value included, printed
    to stderr. In a tool whose entire purpose is keeping the password out of the
    shell history and the process list, printing it into the terminal scrollback
    and into every CI log that captures stderr is the same leak by a shorter
    route, so the refusal here is built by hand: option names are repeated,
    anything that is not an option name is replaced rather than echoed.
    """
    if not extras:
        return
    names: list[str] = []
    for item in extras:
        if item.startswith("-"):
            # ``--password=hunter2`` arrives as one token; keep the name only.
            names.append(item.split("=", 1)[0])
        elif not names or names[-1] != VALUE_WITHHELD:
            names.append(VALUE_WITHHELD)
    lines = [
        "This tool does not take " + ", ".join(names) + ".",
        "  The values are not repeated above, in case one of them is the password.",
    ]
    if any(
        word in name.lower()
        for name in names
        for word in ("pass", "secret", "token", "credential")
    ):
        lines.append(
            f"  The password is read from {PASSWORD_VARIABLE} in the environment and is "
            "deliberately"
        )
        lines.append(
            "  not an argument, because an argument is in the shell history and in the "
            "process"
        )
        lines.append("  list of whatever host this runs on.")
    lines.append("  Run with --help for what it does take.")
    raise Refused("\n".join(lines))


def check_count(value: str, flag: str) -> int:
    """A whole number of at least one, refused without repeating what was typed.

    The two counting options are read as text and converted here rather than by
    ``type=int``, for the reason ``check_unknown`` exists: argparse's conversion
    failure prints ``invalid int value: 'hunter2'``, and this driver must have
    no path at all that echoes something a person typed.
    """
    try:
        number = int(str(value).strip())
    except ValueError:
        raise Refused(
            f"{flag} takes a whole number. What was given is not shown, in case it is "
            "the password."
        ) from None
    if number < 1:
        raise Refused(f"{flag} must be at least 1.")
    return number


@dataclass
class Measured:
    """What was measured, and everything needed to judge the figures.

    The same idea as ``time_pages_against.Measured`` and deliberately not the
    same class: that one reads the database directly — migration head, index
    presence, ``work_mem`` — and this one holds only an HTTP client, so every
    one of those fields would have to be ``None`` with an explanation. What a
    deployment can be asked for instead is what it is running (the build it was
    made from) and what it is holding (the headline counts the Overview itself
    reports), and those are what is recorded here.
    """

    deployment: str = ""
    username: str = ""
    commit: str = ""
    rounds: int = 0
    window_days: int = 0
    version: str = ""
    build_date: str = ""
    build_time: str = ""
    conversations: int = 0
    prompts: int = 0
    active_people: int = 0
    licensed_people: int = 0
    persona_user_id: str = ""
    department_filtered: str = ""
    app_filtered: str = ""
    #: Set from the requests the run actually made, never from the fact that
    #: the code is supposed to make only one of them. It starts false so that a
    #: run which ended before anything could be counted reports "not proven"
    #: rather than printing a promise nothing checked.
    wrote_nothing: bool = False
    notes: list[str] = field(default_factory=list)

    def lines(self) -> list[str]:
        """The facts block, shapes and words rather than colour (``docs/ux.md``)."""
        built = (
            f"● {self.version or 'unknown version'}, built {self.build_date} "
            f"{self.build_time}".rstrip()
            if self.version or self.build_date
            else "○ unknown — the deployment did not say what it was built from"
        )
        narrowed = ", ".join(
            part
            for part in (
                f"department {self.department_filtered!r}" if self.department_filtered else "",
                f"app {self.app_filtered!r}" if self.app_filtered else "",
            )
            if part
        )
        return [
            f"  deployment               {self.deployment}",
            f"  signed in as             {self.username}",
            f"  running                  {built}",
            f"  code measured against    {self.commit or 'unknown commit'}",
            f"  conversations            {self.conversations:,}",
            f"  prompts                  {self.prompts:,}",
            f"  people                   {self.active_people:,} used Copilot, "
            f"{self.licensed_people:,} hold a licence",
            f"  rounds per page          {self.rounds}"
            + ("  (p95 is the worst round, not an interpolation)" if self.rounds < 20 else ""),
            f"  filter window            last {min(14, self.window_days)} days"
            + (f", narrowed to {narrowed}" if narrowed else ", no department or app to narrow to"),
            "  wrote to the deployment  "
            + (
                "● nothing — one sign-in POST, every other request a GET"
                if self.wrote_nothing
                else "○ not proven — the run did not count its own requests; see the notes"
            ),
            "  comparable with ASGI     ○ no — " + NOT_COMPARABLE,
        ]


def _commit() -> str:
    """The checkout these page definitions came from, or an empty string."""
    try:
        return subprocess.run(
            # ``safe.directory`` for this one command only, for the reason
            # ``run.repository_commit`` gives: a driver is usually launched into
            # a container that shares the worktree but not the user that owns
            # it, and git then refuses the repository outright, which silently
            # writes an empty commit into the figures of the run the results
            # table has to attribute. Not imported from ``run`` because that
            # module sets a scratch ``DATABASE_URL`` and pulls in uvicorn and
            # every worker stage, and the whole point of this driver is that it
            # opens no database.
            ["git", "-c", f"safe.directory={_ROOT}", "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, cwd=_ROOT, timeout=10, check=True,
        ).stdout.strip()
    except Exception:  # pragma: no cover - a tarball with no git history
        return ""


def _days_ago(days: int) -> str:
    return (date.today() - timedelta(days=days)).isoformat()


async def sign_in(client: Any, username: str, password: str) -> str:
    """Return a bearer token, or refuse with what the deployment said.

    The reply is never printed and the token is never logged: it is a
    credential for the rest of the run, and a driver that echoes one is a driver
    that puts it in a terminal scrollback and a CI log.
    """
    reply = await client.post(
        "/auth/login", json={"username": username, "password": password}
    )
    if reply.status_code == 429:
        raise Refused(
            "The deployment is throttling sign-ins for this account and address.\n"
            "  That is the product's own protection, not a fault: five failures in "
            "fifteen\n"
            "  minutes locks the pair. Wait fifteen minutes, check the password, and "
            "run again."
        )
    if reply.status_code != 200:
        raise Refused(
            f"Could not sign in as {username!r}: the deployment answered "
            f"{reply.status_code}.\n"
            f"  Set {PASSWORD_VARIABLE} to the right password for that account. Note "
            "that failures\n"
            "  are counted: five for this account from this address in fifteen minutes "
            "and the\n"
            "  next attempt is refused by the product itself."
        )
    token = str((reply.json() or {}).get("access_token") or "")
    if not token:
        raise Refused(
            "The sign-in succeeded but no token came back, so nothing could be measured."
        )
    return token


async def check_can_see_pages(client: Any, username: str) -> None:
    """Refuse an account that is not allowed to open the organisation pages."""
    reply = await client.get("/auth/me")
    if reply.status_code != 200:
        raise Refused(
            f"The token was not accepted by /auth/me ({reply.status_code}), so nothing "
            "could be measured."
        )
    body = reply.json() or {}
    if not body.get("can_view_org"):
        raise Refused(
            f"{username!r} cannot see the organisation pages on this deployment.\n"
            "  Most of the page list is behind that gate, so what would come back is a "
            "table of\n"
            "  403s that still reads like a set of timings. Measure as an account with "
            "the\n"
            "  organisation view."
        )


async def read_facts(client: Any, *, rounds: int, window_days: int) -> Measured:
    """Ask the deployment what it is running and what it is holding. GETs only."""
    facts = Measured(rounds=rounds, window_days=window_days, commit=_commit())

    async def body(path: str) -> Any:
        reply = await client.get(path)
        return reply.json() if reply.status_code == 200 else None

    about = await body("/metrics/about") or {}
    facts.version = str(about.get("version") or "")
    facts.build_date = str(about.get("build_date") or "")
    facts.build_time = str(about.get("build_time") or "")
    summary = await body("/metrics/summary") or {}
    facts.conversations = int(summary.get("tasks") or 0)
    facts.prompts = int(summary.get("prompts") or 0)
    facts.active_people = int(summary.get("people") or 0)
    facts.licensed_people = int(summary.get("licensed") or 0)
    if not facts.conversations:
        facts.notes.append(
            "The deployment reported no conversations, so every page is being timed "
            "against an empty report. An empty page answers quickly and truthfully, "
            "and the table that comes out reads exactly like a fast product."
        )
    return facts


async def choose_persona(client: Any) -> str:
    """A person with usage, for the one page that is about somebody in particular.

    Asked of the product's own route rather than hard-coded or taken from the
    signed-in account's persona, so *People coaching* is timed against somebody
    who was actually collected. An empty string if nobody has used Copilot,
    which the caller reports rather than papering over.
    """
    reply = await client.get("/metrics/usage/people?limit=1")
    if reply.status_code != 200:
        return ""
    rows = (reply.json() or {}).get("rows") or []
    return str(rows[0].get("user_id") or "") if rows else ""


async def choose_filters(client: Any) -> tuple[str, str]:
    """A department and a Copilot app this tenant actually has.

    The same question ``pages._options`` asks, over HTTP instead of ASGI, so the
    narrowed pass narrows to something that exists and therefore does the work a
    real filtered query does.
    """
    reply = await client.get("/metrics/filters")
    if reply.status_code != 200:
        return "", ""
    body = reply.json() or {}

    def first(key: str) -> str:
        for row in body.get(key) or []:
            value = row.get("name") if isinstance(row, dict) else row
            if value:
                return str(value)
        return ""

    return first("departments"), first("apps")


async def time_live_pages(
    client: Any, *, persona_user_id: str, window_days: int, rounds: int, query: str
) -> list[Any]:
    """Open every page ``rounds`` times, unfiltered and then narrowed.

    The measuring is ``pages.measure_requests`` and the batching is
    ``pages.request_batches``, called rather than copied: a page whose request
    order changes must change in one place, and the reason the page list was
    moved out of ``pages.py`` in the first place is that a second copy is a
    second thing nobody updates.
    """
    from tests.page_list import PAGES, page_request_url
    from tests.scale.pages import PageTiming, measure_requests, request_batches

    results: list[Any] = []
    for filtered, filters in ((False, ""), (True, query)):
        for page, paths in PAGES:
            timing = PageTiming(page=page, filtered=filtered, rounds=rounds)
            urls = [page_request_url(p, filters=filters, persona=persona_user_id) for p in paths]
            for _ in range(rounds):
                serial, replies = await measure_requests(client, [[u] for u in urls])
                timing.seconds.append(serial)
                wall, concurrent = await measure_requests(
                    client, request_batches(page, urls)
                )
                timing.wall_seconds.append(wall)
                for url, reply, took in replies + concurrent:
                    if took > timing.slowest_seconds:
                        timing.slowest_seconds = took
                        timing.slowest_path = url
                    timing.bytes_returned = max(timing.bytes_returned, len(reply.content))
                    if reply.status_code != 200:
                        note = f"{url} -> {reply.status_code}"
                        if note not in timing.errors:
                            timing.errors.append(note)
            results.append(timing)
    return results


def summary(timings: list[Any], facts: Measured) -> str:
    """The verdict first, then the facts, then the table — ``run.py``'s order."""
    from tests.scale.pages import report

    over = [
        t
        for t in timings
        if not t.errors
        and (t.wall_p95 if t.wall_seconds else t.p95)
        > (COACHING_TARGET_SECONDS if t.page == "Your coaching" else TARGET_SECONDS)
    ]
    broken = [t for t in timings if t.errors]
    if not timings:
        verdict = "Nothing was timed."
    elif over or broken:
        verdict = (
            f"{len(over)} of {len(timings)} page passes are over target"
            + (f", and {len(broken)} could not be opened" if broken else "")
            + "."
        )
    else:
        verdict = f"All {len(timings)} page passes are within target."
    return "\n".join(
        [
            verdict,
            "",
            "What was measured",
            *facts.lines(),
            *[f"  note                     {note}" for note in facts.notes],
            "",
            "How the pages answered",
            *report(timings, target=TARGET_SECONDS),
        ]
    )


def as_json(timings: list[Any], facts: Measured) -> str:
    """The same figures as the table, in the shape the other drivers write them."""
    from datetime import datetime, timezone

    from tests.scale.pages import page_figures

    return json.dumps(
        {
            "ran_at": datetime.now(timezone.utc).isoformat(),
            "measured_over": "http",
            # The warning travels with the figures: a file read six months from
            # now has to say why it cannot be put beside the ASGI tables without
            # its reader having this script to hand.
            "not_comparable_with_asgi": NOT_COMPARABLE,
            "measured": asdict(facts),
            "targets": {
                "seconds": TARGET_SECONDS,
                "your_coaching_seconds": COACHING_TARGET_SECONDS,
            },
            "pages": page_figures(timings),
        },
        indent=2,
        default=str,
    )


async def _main(args: argparse.Namespace, password: str) -> int:
    import httpx

    from tests.page_list import PAGES

    # Every request the run makes passes through here, so "it wrote nothing" is
    # counted rather than claimed. The method and the path are kept; the query
    # string is not, because it carries the slicers and there is no reason to
    # hold them twice.
    not_gets: list[str] = []

    async def note_request(request: Any) -> None:
        if request.method != "GET":
            not_gets.append(f"{request.method} {request.url.path}")

    async with httpx.AsyncClient(
        base_url=args.base_url, timeout=120.0, event_hooks={"request": [note_request]}
    ) as client:
        token = await sign_in(client, args.username, password)
        client.headers["Authorization"] = f"Bearer {token}"
        await check_can_see_pages(client, args.username)
        facts = await read_facts(client, rounds=args.rounds, window_days=args.window_days)
        facts.deployment = args.base_url
        facts.username = args.username
        persona = args.persona or await choose_persona(client)
        facts.persona_user_id = persona
        if not persona:
            facts.notes.append(
                "Nobody in this deployment has used Copilot, so People coaching was "
                "timed against a person id that is empty and its figure means nothing."
            )
        department, copilot_app = await choose_filters(client)
        facts.department_filtered, facts.app_filtered = department, copilot_app
        narrowed = []
        if department:
            narrowed.append(f"department={quote(department)}")
        if copilot_app:
            narrowed.append(f"app={quote(copilot_app)}")
        narrowed.append(f"date_from={_days_ago(min(14, args.window_days))}")
        query = "?" + "&".join(narrowed)

        print(
            f"Timing {len(PAGES)} pages x 2 filter passes x {args.rounds} round(s) "
            f"against {args.base_url}.\n"
            "Nothing will be written: one sign-in, then GETs.",
            flush=True,
        )
        timings = await time_live_pages(
            client,
            persona_user_id=persona,
            window_days=args.window_days,
            rounds=args.rounds,
            query=query,
        )
    facts.wrote_nothing = not_gets == ["POST /auth/login"]
    if not facts.wrote_nothing:
        facts.notes.append(
            "This run made requests that were not the one sign-in and not GETs: "
            + ", ".join(sorted(set(not_gets)))
            + ". This driver is supposed to make exactly one POST and nothing else, so "
            "that is a fault in the driver and the deployment may have been written to."
        )
    print("\n" + summary(timings, facts))
    Path(args.json).write_text(as_json(timings, facts), encoding="utf-8")
    print(f"\nFigures written to {args.json}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Time every page against a running deployment, over the network. Signs in "
            "and then makes GETs; writes nothing."
        )
    )
    parser.add_argument(
        "base_url", nargs="?", default="",
        help="the deployment to measure, for example https://copilot-insights.example",
    )
    parser.add_argument(
        "--username", default="admin",
        help="the account to sign in as; it needs the organisation view (default admin)",
    )
    # Read as text and converted in ``check_count``: see the reason there.
    parser.add_argument(
        "--rounds", default="3",
        help="how many times to open each page (default 3, as the harness uses)",
    )
    parser.add_argument(
        "--window-days", default="30", dest="window_days",
        help="how many days the narrowed pass's date range sits inside (default 30)",
    )
    parser.add_argument(
        "--persona", default="",
        help=(
            "the person id People coaching is timed against (default: the busiest "
            "person the deployment reports)"
        ),
    )
    parser.add_argument(
        "--json", default="live-page-timings.json",
        help="write the same figures here, so a later run can be compared to this one",
    )
    # ``parse_known_args`` rather than ``parse_args`` so that an argument this
    # tool does not take is refused by ``check_unknown``, which names it without
    # repeating its value.
    args, extras = parser.parse_known_args(argv)
    try:
        check_unknown(extras)
        args.base_url = check_base_url(args.base_url)
        args.rounds = check_count(args.rounds, "--rounds")
        args.window_days = check_count(args.window_days, "--window-days")
        password = check_password(os.environ.get(PASSWORD_VARIABLE))
    except Refused as refusal:
        print(f"\n{refusal}\n", file=sys.stderr)
        return 2
    try:
        return asyncio.run(_main(args, password))
    except Refused as refusal:
        print(f"\n{refusal}\n", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
