"""The executive briefing: a window against the window before it, in sentences.

``docs/vision.md`` promises an executive "a plain-English briefing comparing the
last 30 days with the 30 before. Every figure is measured and every sentence is
assembled from fixed thresholds; no model writes any of it, so it can be read
out in front of a customer."

That sentence is the whole specification, and three things follow from it.

**No model touches this file.** Not to write a sentence, not to pick which
figure matters, not to soften a number. Every word a reader sees comes from a
template in this module with measured figures substituted in, and every
comparison word — *up*, *about level*, *down sharply* — comes from
:data:`MOVES`, a fixed ladder of thresholds. Two tenants with the same figures
get the same briefing, this month and next year. That is what makes it safe to
read out loud.

**Every figure comes from the function the matching page already uses.** The
adoption figures come from :mod:`api.usage`, the Cowork figures from
:func:`api.metrics.summary`, the brief scores from
:func:`api.metrics.analysis_report`, the credits from
:func:`api.metrics.exec_costs`. Writing a second set of queries here would mean
a briefing that quietly disagrees with the page it summarises, which is the one
failure nobody would catch until a customer did.

**It is the executive cut, so it names nobody.** The filters are narrowed
through :func:`api.usage.exec_app_filter` and :func:`api.metrics.exec_filter`,
which drop the person, department, manager and country slicers; the one place a
group is named — the busiest department — goes through
:func:`api.metrics._fold_small` at the configured minimum group size, so a
department too small to hide in is never named at all.

**The words describe the movement, never whether it is good.** A briefing that
decided a rising figure was "worrying" would be editorialising, and the reader
is the one qualified to judge. Unused licences going up and conversations going
up get the same word, because they are the same movement.

What the briefing deliberately does **not** do: estimate time saved or money
saved (``docs/vision.md`` → *Measured, not invented*), and score any named
person (``docs/implementation/07-privacy-and-data.md`` — coaching scores may
not be used for performance management, and a briefing is read by the people
who would).
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from api import metrics, observed_usage, usage
from api.metrics import TaskFilter, _round, min_group_size
from api.usage import AppFilter
from shared.db import gather_reads
from shared.models import Conversation, LicensedUser

#: How long the window is when the reader has not chosen a date range. Thirty
#: days against the thirty before is what ``docs/vision.md`` promises, and it is
#: long enough that one quiet week does not move every sentence.
WINDOW_DAYS = 30

#: The comparison ladder. ``(at least this much change, the word, the shape)``,
#: read top down and applied to the percentage change for a count or to the
#: difference in percentage points for a percentage.
#:
#: Fixed on purpose and published in the payload: a reader who wants to know
#: why last month said "up" and this month says "about level" can be shown the
#: ladder, and nothing about it depends on the tenant, the month or a model.
#:
#: A figure takes the first band whose floor it reaches, so a boundary always
#: gets the milder of the two words: exactly 3% is "up" rather than "up
#: sharply", and exactly -3% is "about level" rather than "down". Milder on
#: purpose — a briefing that upgrades a borderline figure to the stronger word
#: is a briefing that overstates, and it would do it in both directions.
MOVES: tuple[tuple[float | None, str, str], ...] = (
    (10.0, "up sharply", "▲▲"),
    (3.0, "up", "▲"),
    (-3.0, "about level", "■"),
    (-10.0, "down", "▼"),
    (None, "down sharply", "▼▼"),
)

#: What to say when there is nothing to compare against, rather than inventing
#: a direction. A figure that went from nothing to something did not rise by a
#: percentage — there is no denominator — so it gets its own words.
UP_FROM_NONE = ("up from none", "▲▲")
DOWN_TO_NONE = ("down to none", "▼▼")
NOT_COMPARABLE = ("not comparable", "○")

#: How much of the licensed population used Copilot, in words.
#: ``(at least this percentage, the phrase)``, read top down.
ADOPTION_BANDS: tuple[tuple[float, str], ...] = (
    (75.0, "most of the people who hold one"),
    (50.0, "more than half of the people who hold one"),
    (25.0, "between a quarter and half of the people who hold one"),
    (10.0, "under a quarter of the people who hold one"),
    (0.0, "almost nobody who holds one"),
)

#: An average brief score out of ten, in words.
#: ``(at least this score, the phrase)``, read top down.
SCORE_BANDS: tuple[tuple[float, str], ...] = (
    (8.0, "strong"),
    (6.0, "solid"),
    (4.0, "mixed"),
    (0.0, "weak"),
)

#: How many conversations an app needs in one of the two windows before its
#: movement is worth a sentence. Without a floor, the biggest mover is always
#: the app that went from one conversation to three, which is noise wearing a
#: large percentage.
MIN_APP_CONVERSATIONS = 10

#: How many bars a comparison chart draws before it stops. A briefing is one
#: screen an executive reads in a minute, and a chart with nineteen departments
#: in it is a table that has been drawn badly. The rows are already sorted
#: busiest first, so what gets cut is always the quiet end.
MAX_CHART_ROWS = 6

#: The seven parts of a good brief, in the words a sentence can use. The same
#: seven keys as :data:`worker.analysis.LEVERS`, and the same words as
#: ``LEVER_LABEL`` in ``frontend/src/lib/analysis.tsx``.
#:
#: Two copies because they do two jobs: the page labels a bar, and this module
#: assembles a whole sentence server-side so that no client ever has to compose
#: one. ``tests/test_briefing.py`` asserts these keys are exactly ``LEVERS``, so
#: an eighth lever cannot arrive without a word for it.
LEVER_WORDS: dict[str, str] = {
    "goal": "the goal",
    "context": "the context",
    "sources": "the sources to use",
    "expectation": "what was expected",
    "deliverable": "the deliverable",
    "guardrails": "the guardrails",
    "done_criteria": "what finished looks like",
}


# --- the two windows -------------------------------------------------------


def _band(value: float, bands: tuple[tuple[float, str], ...]) -> str:
    """The first phrase whose floor ``value`` reaches."""
    for floor, phrase in bands:
        if value >= floor:
            return phrase
    return bands[-1][1]


def _n(value: int | float | None) -> str:
    """A figure with thousands separators, or a dash when there isn't one."""
    if value is None:
        return "—"
    if isinstance(value, float) and value != int(value):
        return f"{value:,.1f}"
    return f"{int(value):,}"


def _count(value: int | float | None, singular: str, plural: str | None = None) -> str:
    """A number and the noun that goes with it, agreeing at one as well as many.

    "1 licences", "1 people used Copilot" and "the 1 days before" are each the
    kind of thing a reader stops on, and a briefing that gets read out loud
    cannot afford one. Regular plurals are made by adding an s; the irregular
    ones are passed in.
    """
    word = singular if value == 1 else (plural or f"{singular}s")
    return f"{_n(value)} {word}"


def _noun(noun: str | tuple[str, str], value: float | None) -> str:
    """The right form of a noun for ``value``, when both forms were given."""
    if isinstance(noun, tuple):
        return noun[0] if value == 1 else noun[1]
    return noun


def _holders(active: int, held: int) -> str:
    """How many licence holders used Copilot, as a clause that agrees at one."""
    if held == 1:
        return f"{_n(active)} of the 1 person who holds a Copilot licence used it"
    return f"{_n(active)} of the {_n(held)} people who hold a Copilot licence used it"


def _money(value: float) -> str:
    """An amount of money, rounded the way the word *about* implies.

    ``_n`` is for counts and averages, and printing money through it gives
    "about AUD 38.0" — one decimal place, which is neither a whole amount nor
    cents and reads as a typo. Whole units above one, cents below it, so a
    genuinely small amount does not round down to "about AUD 0".
    """
    if abs(value) < 1:
        return f"{value:,.2f}"
    return f"{round(value):,}"


def _day(value: date | None) -> str:
    """``18 November 2026`` — the way a person writes a date out loud."""
    if value is None:
        return "—"
    return f"{value.day} {value.strftime('%B')} {value.year}"


def windows(
    date_from: date | None, date_to: date | None, latest: date | None
) -> tuple[tuple[date, date] | None, tuple[date, date] | None]:
    """The window to report on, and the equally long one immediately before it.

    The reader's own date range wins, because the filter bar is one shared
    control and a briefing that ignored it would contradict every other page
    with the same dates at the top.

    Half a range is still a range: given only a start, the window runs
    :data:`WINDOW_DAYS` forward from it; given only an end, it runs backwards to
    it. Given neither, it ends on ``latest`` — the last day anything was
    collected — rather than today, because collection runs behind the calendar
    and a window ending today would always report the last day or two as a
    collapse in use.

    The comparison window is always the same number of days ending the day
    before the window starts. Thirty days against twenty-eight would be a
    comparison of two different-sized things, which is the one way a
    period-over-period figure lies without anybody noticing.
    """
    if date_from and date_to:
        start, end = date_from, date_to
    elif date_to:
        start, end = date_to - timedelta(days=WINDOW_DAYS - 1), date_to
    elif date_from:
        start, end = date_from, date_from + timedelta(days=WINDOW_DAYS - 1)
    elif latest:
        start, end = latest - timedelta(days=WINDOW_DAYS - 1), latest
    else:
        return None, None
    if end < start:
        start, end = end, start
    days = (end - start).days + 1
    prev_end = start - timedelta(days=1)
    return (start, end), (prev_end - timedelta(days=days - 1), prev_end)


def _labels(days: int, end: date) -> tuple[str, str]:
    """The two window names every sentence embeds, as a count and its noun.

    :func:`windows` happily accepts a single day, and the label was built as
    ``f"the {days} days to …"`` — so a reader who picked one date on the filter
    bar got "the 1 days to 20 November 2026" in every sentence on the page.
    """
    return f"the {_count(days, 'day')} to {_day(end)}", f"the {_count(days, 'day')} before"


def _app_window(f: AppFilter, w: tuple[date, date]) -> AppFilter:
    """The reader's app filter, narrowed to one window and stripped of people."""
    out = usage.exec_app_filter(f)
    out.date_from, out.date_to = w
    return out


def _task_window(f: AppFilter, w: tuple[date, date]) -> TaskFilter:
    """The same window as a Cowork filter.

    The two filters are different classes carrying the same slicers
    (``api/usage.py`` explains why), and the briefing holds one of them, so the
    Cowork half is built here rather than asking the route for both.
    """
    return TaskFilter(
        date_from=w[0],
        date_to=w[1],
        kinds=list(f.kinds),
        include_excluded=f.include_excluded,
    )


# --- movement --------------------------------------------------------------


def move(
    now: float | None, before: float | None, *, points: bool = False
) -> dict[str, Any]:
    """This window's figure against the last one, as a word and a shape.

    ``points=True`` for a figure that is itself a percentage: a share that went
    from 20% to 25% rose by five percentage points, and calling that "up 25%"
    is the oldest wrong sentence in reporting.

    Status is a shape **and** a word, never a colour
    (``standards/ux.md``): every return carries both, and the page is free to
    add colour on top but never instead.
    """
    out: dict[str, Any] = {
        "value": now,
        "previous": before,
        "change": None,
        "change_pct": None,
        "points": points,
    }
    if now is None or before is None:
        out["direction"], out["mark"] = NOT_COMPARABLE
        return out
    out["change"] = _round(now - before)
    if points:
        out["direction"], out["mark"] = _word(now - before)
        return out
    if before == 0 and now == 0:
        out["direction"], out["mark"] = "about level", "■"
        return out
    if before == 0:
        out["direction"], out["mark"] = UP_FROM_NONE
        return out
    if now == 0:
        out["direction"], out["mark"] = DOWN_TO_NONE
        return out
    out["change_pct"] = _round((now - before) * 100 / before)
    out["direction"], out["mark"] = _word(out["change_pct"])
    return out


def _word(change: float) -> tuple[str, str]:
    """``change`` — a percentage or a number of points — as a word and a shape."""
    for floor, phrase, mark in MOVES:
        if floor is None or change >= floor:
            return phrase, mark
    return MOVES[-1][1], MOVES[-1][2]


def phrase(m: dict[str, Any], noun: str | tuple[str, str], prev_label: str) -> str:
    """The comparison half of a sentence: "up 12% on the 3,850 conversations…".

    Assembled here rather than in the client for the reason the whole module
    exists: the sentence a customer hears must be the sentence the server
    measured, not one a page rebuilt from parts.

    ``noun`` names what the earlier figure *was*, and it is not decoration — an
    average score of 8 compared against "the 4 before" reads as four briefs
    until the noun says "out of 10". Pass an empty string for a percentage,
    where the ``%`` already says it, and a ``(singular, plural)`` pair for a
    countable noun, so a window with one conversation in it does not read "the
    1 conversations".

    The word *sharply* is deliberately not repeated here. It is already on the
    movement's direction and shape, which the page shows beside the sentence,
    and twice in one line reads as emphasis the figures did not ask for.
    """
    direction = m["direction"]
    if direction == NOT_COMPARABLE[0]:
        return f"there is no figure for {prev_label} to compare it with"
    before = f"{_n(m['previous'])}%" if m["points"] else _n(m["previous"])
    was = f"the {before} {_noun(noun, m['previous'])}".rstrip()
    if direction == UP_FROM_NONE[0]:
        # Only a noun that counts things can be "no <noun>": a score compared
        # against "out of 10" would read "up from no out of 10", which is not a
        # sentence. A pair says the noun counts, and takes the plural whatever
        # the earlier figure was.
        plural = _noun(noun, 0) if isinstance(noun, tuple) else ""
        return f"up from {f'no {plural}' if plural else 'none'} in {prev_label}"
    if direction == DOWN_TO_NONE[0]:
        return f"down from {was} in {prev_label}"
    if direction == "about level":
        return f"about level with {was} in {prev_label}"
    size = (
        f"{_n(abs(m['change']))} points" if m["points"] else f"{_n(abs(m['change_pct']))}%"
    )
    way = "up" if direction.startswith("up") else "down"
    return f"{way} {size} on {was} in {prev_label}"


def sentence(text: str, *, measure: str | None = None, m: dict | None = None) -> dict:
    """One line of the briefing, with the movement behind it when there is one."""
    return {"text": text, "measure": measure, "movement": m}


def section(
    key: str, title: str, *, sentences: list[dict] | None = None, note: str | None = None
) -> dict:
    """One headed group of sentences, present even when it has nothing to say.

    A section with no data says so in the reader's words instead of vanishing:
    a briefing that silently drops its cost section on a tenant with no credits
    export looks identical to one where costs collapsed to nothing.
    """
    return {
        "key": key,
        "title": title,
        "available": bool(sentences),
        "note": note,
        "sentences": sentences or [],
    }


# --- the briefing ----------------------------------------------------------


async def _usage_window(session: AsyncSession, f: AppFilter) -> dict[str, Any]:
    """Every-Copilot-app counts for one window: the summary and the apps.

    ``usage._summary`` and ``usage._apps`` rather than the whole
    :func:`api.usage.usage_report`, because the briefing runs them twice and
    needs neither the month-by-month pivot nor the engagement bands nor the
    slicer's list of app names. The two it does need are the same two the Usage
    page counts with, which is the point — the briefing must not be able to
    disagree with the page it summarises.
    """
    summary = await usage._summary(session, f)
    if await observed_usage.active(session):
        p = observed_usage.prompt_population(f, usage_rules=False)
        summary["event_only_licensed"] = int(await session.scalar(
            select(func.count()).select_from(LicensedUser)
            .outerjoin(metrics.EntraUser, metrics.EntraUser.user_id == LicensedUser.user_id)
            .where(*metrics._people_conditions(f),
                LicensedUser.user_id.in_(observed_usage.event_activity_users(f)),
                LicensedUser.user_id.not_in(select(p.c.user_id)))
        ) or 0)
        summary["observed_population"] = True
    return {"summary": summary, "apps": await usage._apps(session, f, summary["conversations"])}


async def _latest_day(session: AsyncSession) -> date | None:
    if await observed_usage.active(session):
        p = observed_usage.prompt_population(AppFilter(), usage_rules=False)
        latest = await session.scalar(select(func.max(p.c.day)))
        return date.fromisoformat(latest) if latest else None
    return await session.scalar(select(func.max(Conversation.conversation_date)))


async def briefing(session: AsyncSession, *, f: AppFilter) -> dict[str, Any]:
    """The whole briefing: both windows measured, then the sentences built.

    Returns the sentences a reader sees, the thresholds that chose their words,
    and the raw figures behind each one, so nothing on the page is a number the
    payload cannot account for.

    Asked in two rounds rather than one at a time (issue #93). Only two things
    have to be known before anything else can be asked — the last day anything
    was collected, which decides the window, and the minimum group size, which
    decides whether a department can be named — so those two go together, and
    then the nine reads the seven sections are built from go together. Before
    this the page took the *sum* of those reads, none of which needed another's
    answer; it now takes the longest of them.

    Nine reads rather than seven jobs, because quality and cost used to be jobs
    that fanned out again for their own two windows. A nested fan-out costs a
    connection: :func:`shared.db.gather_reads` hands every job a session of its
    own and a nested call ignores the one it was handed, so each of those two
    jobs held a session it never used at all, for as long as its own two reads
    took — two of this page's connections held open doing nothing, at the
    moment it is holding the most of them. Their four reads are siblings here
    instead, and the two sections are assembled from the figures afterwards
    like the other five.

    ``_usage_window`` nests one the same way, through
    :func:`api.usage._summary`, and is deliberately left as it is: the session
    it is handed is the one :func:`api.usage._apps` then reads on, so it is a
    session briefly idle rather than one held and never used. Flattening it
    would mean this module asking the Usage page's questions itself, which is
    the one thing the module header rules out.
    """
    latest, min_group = await gather_reads(
        session,
        _latest_day,
        min_group_size,
    )
    window, previous = windows(f.date_from, f.date_to, latest)

    if window is None or previous is None:
        return {
            "has_data": False,
            "window": None,
            "previous": None,
            "collected_to": latest.isoformat() if latest else None,
            "min_group": min_group,
            "thresholds": _thresholds(min_group),
            "headline": None,
            "figures": [],
            "sections": [],
            "charts": None,
        }

    days = (window[1] - window[0]).days + 1
    now_label, prev_label = _labels(days, window[1])
    # One clock reading for the monthly pivot's open upper bound, for the reason
    # ``api.usage.usage_report`` reads it once: two readings either side of a
    # month boundary name different calendar slots.
    today = datetime.now(timezone.utc).date()

    # Both windows of every figure set, and the one section that still reads for
    # itself. All nine are independent of the other eight. Departments is left
    # whole rather than unpicked into its query because the fold that keeps a
    # small department unnamed belongs beside the sentence that names the big
    # one; quality and cost hand their figures back instead, so neither of them
    # holds a session open while a second fan-out does the work.
    (
        now_apps,
        was_apps,
        now_work,
        was_work,
        chart_reads,
        now_quality,
        was_quality,
        now_cost,
        was_cost,
    ) = await gather_reads(
        session,
        lambda s: _usage_window(s, _app_window(f, window)),
        lambda s: _usage_window(s, _app_window(f, previous)),
        lambda s: metrics.summary(s, f=_task_window(f, window)),
        lambda s: metrics.summary(s, f=_task_window(f, previous)),
        lambda s: _chart_reads(s, f, window, previous, min_group, today),
        lambda s: metrics.analysis_report(s, f=_task_window(f, window)),
        lambda s: metrics.analysis_report(s, f=_task_window(f, previous)),
        lambda s: metrics.exec_costs(s, f=_task_window(f, window)),
        lambda s: metrics.exec_costs(s, f=_task_window(f, previous)),
    )

    # The order the reader reads them in, which is not the order they finished:
    # who, how much, which app, where, then the three Cowork sections. *Which
    # app* comes before *where* because it narrows the same question — what
    # people did — while a department is a change of subject.
    sections = [
        _adoption(now_apps, was_apps, now_label, prev_label),
        _volume(now_apps, was_apps, now_label, prev_label, days),
        _apps_section(now_apps, was_apps, prev_label),
        _departments_section(chart_reads["now_departments"], min_group, now_label),
        _cowork(now_work, was_work, now_label, prev_label),
        _quality(now_quality, was_quality, prev_label),
        _cost(now_cost, was_cost, prev_label),
    ]

    return {
        "has_data": now_apps["summary"]["conversations"] > 0
        or was_apps["summary"]["conversations"] > 0,
        "window": {"from": window[0].isoformat(), "to": window[1].isoformat(), "days": days},
        "previous": {
            "from": previous[0].isoformat(),
            "to": previous[1].isoformat(),
            "days": days,
        },
        "collected_to": latest.isoformat() if latest else None,
        "min_group": min_group,
        "thresholds": _thresholds(min_group),
        "headline": _headline(now_apps, was_apps, now_label, prev_label),
        "figures": _figures(now_apps, was_apps, now_quality, was_quality),
        "sections": sections,
        "charts": _charts(
            reads=chart_reads,
            now_apps=now_apps,
            was_apps=was_apps,
            now_work=now_work,
            was_work=was_work,
            now_quality=now_quality,
            was_quality=was_quality,
            now_cost=now_cost,
            was_cost=was_cost,
            window=window,
            previous=previous,
        ),
    }


def _thresholds(min_group: int) -> dict[str, Any]:
    """Every rule that chose a word, as data.

    Published rather than buried so the page can show a reader why a sentence
    says what it says — the difference between a briefing and an opinion.
    """
    return {
        "window_days": WINDOW_DAYS,
        "moves": [
            {"at_least": floor, "word": word, "mark": mark} for floor, word, mark in MOVES
        ],
        "adoption": [{"at_least": floor, "phrase": p} for floor, p in ADOPTION_BANDS],
        "score": [{"at_least": floor, "phrase": p} for floor, p in SCORE_BANDS],
        "min_app_conversations": MIN_APP_CONVERSATIONS,
        "min_group": min_group,
    }


def _headline(
    now: dict, was: dict, now_label: str, prev_label: str
) -> dict[str, Any] | None:
    """One sentence an executive could read out on its own."""
    s, p = now["summary"], was["summary"]
    if not s["licensed_users"] and not s["conversations"]:
        return None
    m = move(s["conversations"], p["conversations"])
    # Licence sync can lag the usage collection, leaving a tenant with plenty of
    # conversations and no licence rows at all. "0 of the 0 people who hold a
    # Copilot licence used it" directly above an adoption section reading "No
    # Copilot licences were found for this tenant" is two sentences that cannot
    # both be read out, so the headline counts people instead.
    who = (
        _holders(s["licensed_active"], s["licensed_users"])
        if s["licensed_users"]
        else f"{_count(s['people'], 'person', 'people')} used Copilot"
    )
    return sentence(
        f"In {now_label}, {who}, across "
        f"{_count(s['conversations'], 'conversation')} — "
        f"{phrase(m, ('conversation', 'conversations'), prev_label)}.",
        measure="conversations",
        m=m,
    )


def _adoption(now: dict, was: dict, now_label: str, prev_label: str) -> dict[str, Any]:
    s, p = now["summary"], was["summary"]
    if not s["licensed_users"]:
        return section(
            "adoption",
            "Who is using Copilot",
            note=(
                "No Copilot licences were found for this tenant, so there is "
                "nothing to measure adoption against."
            ),
        )
    out = []
    active = move(s["adoption_pct"], p["adoption_pct"], points=True)
    band = (
        "nobody who holds one"
        if not s["licensed_active"]
        else _band(s["adoption_pct"] or 0, ADOPTION_BANDS)
    )
    out.append(
        sentence(
            f"{_holders(s['licensed_active'], s['licensed_users'])} in "
            f"{now_label} — {band}. "
            f"That is {phrase(active, '', prev_label)}.",
            measure="adoption_pct",
            m=active,
        )
    )
    event_now = int(s.get("event_only_licensed", 0))
    event_was = int(p.get("event_only_licensed", 0))
    unused_now = max(s["licensed_users"] - s["licensed_active"] - event_now, 0)
    unused_was = max(p["licensed_users"] - p["licensed_active"] - event_was, 0)
    m = move(unused_now, unused_was)
    # "0 licences recorded no Copilot use at all" is a double negative the
    # reader has to unpick, and at exactly one it also says "1 licences". Both
    # were found by reading the real briefing rather than the tests.
    both_windows = unused_now == 0 and unused_was == 0
    lead = (
        "Every Copilot licence was used at least once"
        if unused_now == 0 and not (event_now or (both_windows and event_was))
        else "No licences were classified as unused" if unused_now == 0
        else f"{_count(unused_now, 'licence')} recorded no Copilot use at all"
    )
    out.append(
        sentence(
            f"{lead}, in {now_label} and in {prev_label}."
            if unused_now == 0 and unused_was == 0
            else f"{lead} — "
            f"{phrase(m, ('unused licence', 'unused licences'), prev_label)}.",
            measure="unused_licences",
            m=m,
        )
    )
    for event_count, label in ((event_now, now_label), (event_was, prev_label)):
        if event_count:
            out.append(sentence(
                f"{_count(event_count, 'licence')} in {label}: "
                "Activity recorded; prompt count unavailable. "
                "These licences are not classified as unused and are not added to prompt-based adoption.",
                measure="event_only_licensed",
            ))
    return section("adoption", "Who is using Copilot", sentences=out)


def _volume(
    now: dict, was: dict, now_label: str, prev_label: str, days: int
) -> dict[str, Any]:
    s, p = now["summary"], was["summary"]
    if not s["conversations"] and not p["conversations"]:
        return section(
            "volume",
            "How much Copilot is being used",
            note="No Copilot conversations were collected in either window.",
        )
    out = []
    convos = move(s["conversations"], p["conversations"])
    out.append(
        sentence(
            f"There {'was' if s['conversations'] == 1 else 'were'} "
            f"{_count(s['conversations'], 'Copilot conversation')} in "
            f"{now_label} — "
            f"{phrase(convos, ('conversation', 'conversations'), prev_label)}.",
            measure="conversations",
            m=convos,
        )
    )
    prompts = move(s["prompts"], p["prompts"])
    out.append(
        sentence(
            (f"There were {_count(s['prompts'], 'observed prompt')} in all, "
             if s.get("observed_population") else f"People sent {_count(s['prompts'], 'prompt')} in all, ")
            +
            f"{_n(s['prompts_per_conversation'])} per conversation on average — "
            f"{phrase(prompts, ('prompt', 'prompts'), prev_label)}.",
            measure="prompts",
            m=prompts,
        )
    )
    people = move(s["people"], p["people"])
    out.append(
        sentence(
            f"{_count(s['people'], 'person', 'people')} used Copilot, on "
            f"{_n(s['active_days'])} of the {_count(days, 'day')} — "
            f"{phrase(people, ('person', 'people'), prev_label)}.",
            measure="people",
            m=people,
        )
    )
    return section("volume", "How much Copilot is being used", sentences=out)


def _apps_section(now: dict, was: dict, prev_label: str) -> dict[str, Any]:
    apps, before = now["apps"], {a["app_name"]: a for a in was["apps"]}
    if not apps:
        return section(
            "apps",
            "Which Copilot apps people use",
            note="No Copilot conversations were collected in this window.",
        )
    out = []
    top = apps[0]
    out.append(
        sentence(
            f"{top['app_name']} was the most used Copilot app, with "
            f"{_count(top['conversations'], 'conversation')} — "
            + (f"present in {_n(top['share_pct'])}% of conversations. "
               "A conversation can appear under more than one app."
               if now["summary"].get("observed_population") else
               f"{_n(top['share_pct'])}% of everything people did with Copilot."),
            measure="top_app",
            m=move(
                top["conversations"],
                (before.get(top["app_name"]) or {}).get("conversations", 0),
            ),
        )
    )
    used = move(now["summary"]["apps_used"], was["summary"]["apps_used"])
    out.append(
        sentence(
            f"People used "
            f"{_count(now['summary']['apps_used'], 'different Copilot app')} — "
            f"{phrase(used, ('app', 'apps'), prev_label)}.",
            measure="apps_used",
            m=used,
        )
    )
    mover = _biggest_mover(apps, before)
    if mover:
        name, m = mover
        out.append(
            sentence(
                f"The app that moved most was {name}, "
                f"{phrase(m, ('conversation', 'conversations'), prev_label)}.",
                measure="app_movement",
                m=m,
            )
        )
    return section("apps", "Which Copilot apps people use", sentences=out)


def _biggest_mover(
    apps: list[dict], before: dict[str, dict]
) -> tuple[str, dict[str, Any]] | None:
    """The app whose use changed most, ignoring apps too small to mean anything.

    An app needs :data:`MIN_APP_CONVERSATIONS` in one window or the other before
    it can win: without that floor the answer is always whichever app went from
    one conversation to three, which is a 200% rise and no news at all.

    An app that arrived from nothing, or stopped entirely, beats every app that
    merely rose or fell — there is no percentage for it, and "people started
    using Excel's Copilot" is the bigger news than any share that moved. Between
    two of those the bigger movement in plain conversations wins: an app that
    lost 500 conversations is the news, not one that gained twelve.
    """
    # The union of both windows, not just this one: an app people have stopped
    # using entirely is absent from ``apps``, and that is precisely the app an
    # executive would want named.
    now_by_name = {a["app_name"]: a["conversations"] for a in apps}
    gone = sorted(
        (b for name, b in before.items() if name not in now_by_name),
        key=lambda b: -b["conversations"],
    )
    candidates = [(a["app_name"], a["conversations"]) for a in apps]
    candidates += [(b["app_name"], 0) for b in gone]

    best: tuple[tuple[float, float], str, dict[str, Any]] | None = None
    for name, now_n in candidates:
        was_n = (before.get(name) or {}).get("conversations", 0)
        if max(now_n, was_n) < MIN_APP_CONVERSATIONS:
            continue
        m = move(now_n, was_n)
        if m["direction"] == "about level":
            continue
        size = abs(m["change_pct"]) if m["change_pct"] is not None else float("inf")
        # Two apps that both arrived from nothing — or both vanished — have no
        # percentage between them, so the number of conversations that actually
        # moved breaks the tie. Ranking them by their position in the list
        # instead put every arrival ahead of every disappearance, so Excel
        # gaining 12 beat Teams losing 500.
        rank = (size, abs(now_n - was_n))
        if best is None or rank > best[0]:
            best = (rank, name, m)
    return (best[1], best[2]) if best else None


def _departments_section(
    rows: list[dict], min_group: int, now_label: str
) -> dict[str, Any]:
    """The busiest department, when one can be named without identifying anybody.

    ``rows`` come from :func:`api.usage._departments` with ``anonymous=True``, so
    every row has at least ``min_group`` people in it and anything smaller has
    been totalled into *Smaller departments*. If the biggest row is that total,
    or is *Unknown*, there is no department to name and the section says so
    rather than reaching past the floor for a name.

    Reads nothing itself. The same rows draw the department chart, and reading
    them twice would be two queries that could disagree with each other on the
    page that shows both.
    """
    named = [
        r
        for r in rows
        if r["department"] not in (metrics.SMALLER_DEPARTMENTS, "Unknown")
        and r["conversations"] > 0
    ]
    if not named:
        return section(
            "departments",
            "Where Copilot is used",
            note=(
                f"No department had {min_group} or more people using Copilot in "
                "this window, so naming one would identify the people in it."
            ),
        )
    top = named[0]
    folded = next(
        (r for r in rows if r["department"] == metrics.SMALLER_DEPARTMENTS), None
    )
    return section(
        "departments",
        "Where Copilot is used",
        sentences=[
            sentence(
                f"{_department_lead(top, folded)} in "
                f"{now_label}, with {_count(top['conversations'], 'conversation')} "
                f"from {_count(top['people'], 'person', 'people')} across "
                f"{_count(top['apps_used'], 'app')}.",
                measure="top_department",
            )
        ],
    )


def _department_lead(top: dict, folded: dict | None) -> str:
    """"Finance used Copilot most", qualified when the superlative overstates.

    Departments smaller than the minimum group size are folded into one
    *Smaller departments* total, which can hold more conversations than the
    biggest department anyone is allowed to name. The qualified form says so in
    full rather than as a clause — "used Copilot most of the departments large
    enough to name" can be read as *most of the departments*, which is a claim
    about how many departments there are.
    """
    if folded and folded["conversations"] > top["conversations"]:
        return (
            f"{top['department']} used Copilot more than any other department "
            "large enough to name"
        )
    return f"{top['department']} used Copilot most"


def _cowork(now: dict, was: dict, now_label: str, prev_label: str) -> dict[str, Any]:
    if not now["tasks"] and not was["tasks"]:
        return section(
            "cowork",
            "Copilot Cowork",
            note=(
                "No Copilot Cowork tasks were collected in either window. Cowork "
                "is one Copilot app among several, and a tenant that does not use "
                "it still has the rest of this briefing."
            ),
        )
    out = []
    tasks = move(now["tasks"], was["tasks"])
    out.append(
        sentence(
            f"People ran {_count(now['tasks'], 'Cowork task')} in {now_label} — "
            f"{phrase(tasks, ('task', 'tasks'), prev_label)}.",
            measure="tasks",
            m=tasks,
        )
    )
    # Only when there were tasks to split up: with none, ``scheduled_pct`` is
    # rightly None, and a sentence built on it would print a share of nothing.
    if now["tasks"]:
        scheduled = move(now["scheduled_pct"], was["scheduled_pct"], points=True)
        out.append(
            sentence(
                f"{_n(now['scheduled_pct'])}% of those tasks ran to a schedule "
                f"rather than being typed by hand — "
                f"{phrase(scheduled, '', prev_label)}.",
                measure="scheduled_pct",
                m=scheduled,
            )
        )
    # A third sentence used to say how many scheduled runs finished with
    # nothing to report, and which way that was moving. It is gone rather than
    # reworded: "finished with nothing to report" was read from Copilot's reply
    # and no reply is stored (``docs/specs/prompts-only-retention.md``). A
    # briefing is prose, so there is nowhere in it to say *unavailable* without
    # claiming a movement — and a sentence reading "0 scheduled runs finished
    # with nothing to report, down from 40" would be good news nobody earned.
    return section("cowork", "Copilot Cowork", sentences=out)


def _quality(now: dict, was: dict, prev_label: str) -> dict[str, Any]:
    """How well people briefed Cowork, with nobody named.

    Aggregates only. ``docs/implementation/07-privacy-and-data.md`` forbids
    using coaching scores for performance management, and a briefing is read by
    exactly the people who would be tempted — so the briefing reports the
    average and the weakest of the seven parts of a good brief, and never a
    person, a team or a department's score.

    Both windows' reports are handed in and the section only builds sentences
    from them, so the early exit it used to take — the "nothing recorded" note
    returned before the earlier window had been read at all — is gone: that
    window is now read beside the current one in :func:`briefing` rather than
    after it. The cost is one wasted read for a tenant with scoring switched
    off, which has no figures to compare either way. What it buys is every
    tenant that *does* score briefs the time of one report instead of two in a
    row, and that is the common case.
    """
    if not now["scored"] or now["average_score"] is None:
        return section(
            "quality",
            "How well people brief Cowork",
            note=(
                "No Cowork briefs have been scored in this window. Scoring is "
                "optional and runs only when the analysis model is switched on."
            ),
        )
    out = []
    avg = move(now["average_score"], was["average_score"])
    out.append(
        sentence(
            f"{_count(now['scored'], 'Cowork brief')} "
            f"{'was' if now['scored'] == 1 else 'were'} scored, averaging "
            f"{_n(now['average_score'])} out of 10 — "
            f"{_band(now['average_score'] or 0, SCORE_BANDS)}. That is "
            f"{phrase(avg, 'out of 10', prev_label)}.",
            measure="average_score",
            m=avg,
        )
    )
    scored = [lv for lv in now["levers"] if lv["average"] is not None]
    if scored:
        weakest = min(scored, key=lambda lv: lv["average"])
        words = LEVER_WORDS.get(weakest["lever"], weakest["lever"])
        out.append(
            sentence(
                f"The part of a brief people covered least well was {words}, "
                f"averaging {_n(weakest['average'])} out of 3.",
                measure="weakest_lever",
            )
        )
    strong = move(now["strong_pct"], was["strong_pct"], points=True)
    out.append(
        sentence(
            f"{_n(now['strong_pct'])}% of scored briefs were strong ones — "
            f"{phrase(strong, '', prev_label)}.",
            measure="strong_pct",
            m=strong,
        )
    )
    return section("quality", "How well people brief Cowork", sentences=out)


def _cost(now: dict, was: dict, prev_label: str) -> dict[str, Any]:
    """What Cowork cost in Copilot Credits, and in money when the price is known.

    What it is spent, never what it saved: ``docs/vision.md`` rules out
    time-saved and money-saved estimates, and a briefing is the most likely
    place for one to be invented.

    Both windows are handed in and this only writes sentences, for the reason
    given in :func:`_quality`: the earlier window is read beside the current
    one in :func:`briefing`, so the early exit that used to return the "nothing
    recorded" note before reading it is gone. A tenant with no credits recorded
    pays for one read it turns out not to need, and every tenant that does have
    credits stops waiting for two reports in a row.
    """
    if not now["credits"]:
        return section(
            "cost",
            "What Cowork costs",
            note=(
                "No Copilot Credit use has been recorded for this window. "
                "Credits are read from Microsoft on every collection run; if "
                "they are missing, the credit permission check on the "
                "Administration page says which permission is short."
            ),
        )
    price = now.get("price") or {}
    currency = price.get("currency")
    out = []
    credits = move(now["credits"], was["credits"])
    # ``is not None`` rather than truthiness: a tenant whose credits are priced
    # at zero has a real, known cost of nothing, and dropping the clause there
    # would look like the price was missing.
    money = (
        f", about {currency} {_money(now['cost'])}"
        if now.get("cost") is not None and currency
        else ""
    )
    out.append(
        sentence(
            f"Cowork used {_count(now['credits'], 'Copilot Credit')}{money} — "
            f"{phrase(credits, ('credit', 'credits'), prev_label)}.",
            measure="credits",
            m=credits,
        )
    )
    per_task = move(now["credits_per_task"], was["credits_per_task"])
    out.append(
        sentence(
            f"That is {_count(now['credits_per_task'], 'credit')} for every "
            f"Cowork task — "
            f"{phrase(per_task, ('credit per task', 'credits per task'), prev_label)}.",
            measure="credits_per_task",
            m=per_task,
        )
    )
    return section("cost", "What Cowork costs", sentences=out)


# --- the charts ------------------------------------------------------------
# Added because a page of sentences is not a dashboard: an executive opening
# this wants to see the shape of the movement before reading the words for it.
# Every series below is drawn from a figure one of the seven sections already
# reports, or from the same ``api.usage`` function the Usage page counts with —
# the module header's rule, which a chart is no exception to. Nothing here
# computes a new figure, and the client is handed finished series so that it
# never aggregates (``api/metrics.py``'s rule).
#
# Two of them need a read the sentences did not: the month-by-month pivot, which
# ``_usage_window`` deliberately skips, and the earlier window's departments,
# which only the current window's were read for. Both go in **one** fan-out job
# rather than two, sequentially on that job's own session, so the whole addition
# costs this page one connection and not three. See :func:`briefing` on why a
# nested fan-out costs a connection that sits idle.


async def _chart_reads(
    session: AsyncSession,
    f: AppFilter,
    window: tuple[date, date],
    previous: tuple[date, date],
    min_group: int,
    today: date,
) -> dict[str, Any]:
    """The series the charts need and the sentences did not, as one job.

    The monthly pivot is read across **both** windows at once, because a chart
    of calendar months is only readable if it spans the comparison as well as
    the window — two separate pivots would have to be stitched together, and a
    month straddling the boundary would appear twice.

    ``today`` is passed in rather than read here for the reason
    :func:`api.usage._monthly` gives: two readings of the clock either side of a
    month boundary name different calendar slots.
    """
    span = _app_window(f, (previous[0], window[1]))
    months = await usage._monthly(session, span, [], today=today)
    now_departments = await usage._departments(
        session, _app_window(f, window), min_group=min_group, anonymous=True
    )
    was_departments = await usage._departments(
        session, _app_window(f, previous), min_group=min_group, anonymous=True
    )
    return {
        "months": months,
        "now_departments": now_departments,
        "was_departments": was_departments,
    }


def _paired(
    now_rows: list[dict],
    was_rows: list[dict],
    *,
    name_key: str,
    value_key: str = "conversations",
    folded: bool = False,
) -> list[dict[str, Any]]:
    """One bar per name, this window beside the one before it.

    For rows that are never withheld — apps — this takes the **union** of both
    windows, for the reason :func:`_biggest_mover` takes it: something people
    have stopped using entirely is absent from this window's rows, and a chart
    that dropped it would show the fall as an absence rather than as a fall.

    ``folded`` is for rows that :func:`api.usage._fold_small` has already been
    over — departments. There, "absent from a window's rows" does not mean
    zero: it means either nobody used Copilot or the group was under the naming
    floor that window and has been totalled into *Smaller departments*. Those
    two cannot be told apart from here, so:

    * a name present only in the **earlier** window is left out entirely. It is
      under the floor *now*, and charting it would both name a group too small
      to name and attach an invented zero to it.
    * a name missing from the earlier window gets ``was = None``, not 0. The
      bar simply isn't drawn, which is what "we can't compare this" looks like.
      A zero would be a figure, and it would be the wrong one.

    Sorted by this window and capped at :data:`MAX_CHART_ROWS`. A name with
    nothing in either window is dropped — it is a row of two zeroes, which is
    space spent saying nothing.
    """
    was = {str(r[name_key]): int(r.get(value_key) or 0) for r in was_rows}
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for r in now_rows:
        name = str(r[name_key])
        seen.add(name)
        earlier = was.get(name, None if folded else 0)
        out.append({"name": name, "now": int(r.get(value_key) or 0), "was": earlier})
    if not folded:
        out += [
            {"name": name, "now": 0, "was": value}
            for name, value in was.items()
            if name not in seen
        ]
    out = [r for r in out if r["now"] or r["was"]]
    out.sort(key=lambda r: (-r["now"], -(r["was"] or 0), r["name"]))
    return out[:MAX_CHART_ROWS]


def _span_months(
    rows: list[dict], window: tuple[date, date], *, keys: tuple[str, ...]
) -> list[dict[str, Any]]:
    """A monthly series marked where this window begins.

    ``starts_window`` is on the calendar month the window opens in, not on every
    month inside it, because a window of thirty days almost never starts on the
    first: the month it opens in holds days from both windows, and a flag
    claiming the whole month belongs to one of them would be false. The page
    draws a divider there and says so in words.
    """
    boundary = usage._month_of(window[0])
    return [
        {
            "month": str(r["month"]),
            **{k: int(r.get(k) or 0) for k in keys},
            "starts_window": str(r["month"]) == boundary,
        }
        for r in rows
    ]


def _credit_months(
    now: dict, was: dict, window: tuple[date, date], previous: tuple[date, date]
) -> list[dict[str, Any]]:
    """Credits a month across both windows, from the two reports already read.

    Summed rather than concatenated: the two windows are disjoint in days but a
    calendar month can hold days from both, and that month has one total.

    Clipped to the months the two windows actually touch. ``cost_report``'s
    monthly list is the union of the credit months with *Azure's whole daily
    cost table*, which is organisation-wide and never sliced by the filter — so
    it arrives carrying every month Azure has ever billed, each with no credits
    on it. Unclipped, a tenant with a year of Azure history would get a briefing
    chart of ten empty bars with the two months it is about lost among them.

    Credits carry a decimal place — ``api.metrics.cost_report`` rounds them to
    one — so they are added as floats and rounded once at the end. Truncated to
    whole credits here, a tenant spending fractions of a credit a month would
    see a chart of zeroes beside a sentence naming a real figure.
    """
    first, last = usage._month_of(previous[0]), usage._month_of(window[1])
    totals: dict[str, float] = {}
    for report in (was, now):
        for r in report.get("monthly") or []:
            month = str(r["month"])
            if first <= month <= last:
                totals[month] = totals.get(month, 0.0) + float(r.get("credits") or 0)
    boundary = usage._month_of(window[0])
    return [
        {"month": m, "credits": _round(totals[m]), "starts_window": m == boundary}
        for m in sorted(totals)
    ]


def _figures(
    now_apps: dict, was_apps: dict, now_quality: dict, was_quality: dict
) -> list[dict[str, Any]]:
    """The four figures across the top, each with the movement behind it.

    Every one of them is a figure a section below already reports, so the tiles
    cannot say something the sentences contradict. ``value`` is ``None`` where
    there is genuinely nothing — a tenant with no licences has no adoption
    percentage, and a zero there would be a measurement nobody took.
    """
    s, p = now_apps["summary"], was_apps["summary"]
    return [
        {
            "key": "people",
            "label": "People using Copilot",
            "value": s["people"],
            "unit": None,
            "movement": move(s["people"], p["people"]),
        },
        {
            "key": "adoption_pct",
            "label": "Of the people who hold a licence",
            "value": s["adoption_pct"] if s["licensed_users"] else None,
            "unit": "%",
            "movement": move(
                s["adoption_pct"] if s["licensed_users"] else None,
                p["adoption_pct"] if p["licensed_users"] else None,
                points=True,
            ),
        },
        {
            "key": "conversations",
            "label": "Copilot conversations",
            "value": s["conversations"],
            "unit": None,
            "movement": move(s["conversations"], p["conversations"]),
        },
        {
            "key": "average_score",
            "label": "Brief score",
            "value": now_quality["average_score"] if now_quality["scored"] else None,
            "unit": " out of 10",
            "movement": move(
                now_quality["average_score"] if now_quality["scored"] else None,
                was_quality["average_score"] if was_quality["scored"] else None,
            ),
        },
    ]


def _charts(
    *,
    reads: dict,
    now_apps: dict,
    was_apps: dict,
    now_work: dict,
    was_work: dict,
    now_quality: dict,
    was_quality: dict,
    now_cost: dict,
    was_cost: dict,
    window: tuple[date, date],
    previous: tuple[date, date],
) -> dict[str, Any]:
    """Every series the page draws, keyed by the section it belongs beside.

    Keyed by section rather than returned as a list so a chart and the sentences
    it illustrates cannot drift apart as either side is edited: the page looks
    up ``charts[section.key]`` and draws nothing if there is nothing there.
    """
    levers = [
        {"name": LEVER_WORDS.get(lv["lever"], lv["lever"]), "average": lv["average"]}
        for lv in now_quality["levers"]
        if lv["average"] is not None
    ]
    return {
        "months_note": (
            "Whole calendar months, so the month this window opens in also holds "
            "days from the window before it."
        ),
        "adoption": _span_months(reads["months"], window, keys=("people",)),
        "volume": _span_months(reads["months"], window, keys=("conversations",)),
        "apps": _paired(now_apps["apps"], was_apps["apps"], name_key="app_name"),
        "departments": _paired(
            reads["now_departments"],
            reads["was_departments"],
            name_key="department",
            folded=True,
        ),
        "departments_note": (
            "A department with no bar for the window before it was under the "
            "size we will name, so there is nothing to compare it against."
        ),
        "cowork": [
            {
                "name": "Ran to a schedule",
                "now": now_work["scheduled_tasks"],
                "was": was_work["scheduled_tasks"],
            },
            {
                "name": "Typed by hand",
                "now": now_work["typed_tasks"],
                "was": was_work["typed_tasks"],
            },
        ],
        "quality": {
            "levers": levers,
            "levers_out_of": 3,
            "weekly": [
                {"week": str(r["week"]), "score": r["average_score"]}
                for r in now_quality["weekly"]
                if r["average_score"] is not None
            ],
            "weekly_out_of": 10,
        },
        "cost": _credit_months(now_cost, was_cost, window, previous),
    }


__all__ = [
    "ADOPTION_BANDS",
    "LEVER_WORDS",
    "MIN_APP_CONVERSATIONS",
    "MOVES",
    "SCORE_BANDS",
    "WINDOW_DAYS",
    "briefing",
    "move",
    "phrase",
    "windows",
]
