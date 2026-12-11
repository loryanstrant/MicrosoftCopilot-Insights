"""Where Copilot is used from: which surface, and where the person works.

The Usage Reporter called this page *Where it's used* and this module is its
replacement (issue #13, ``docs/parity.md``). It is worth being exact about what
"where" can honestly mean here, because the obvious reading is the one the data
does not support:

**There is no device, network or map location anywhere in what we collect.**
Graph's interaction history carries no IP address, no user agent, no device id
and no coordinates, and neither does Purview's audit record — verified against
``shared/models.py`` and ``docs/sources/``. Nothing in this product can say
somebody used Copilot from home, from a phone, or from Sydney.

So the page answers the question from the two things that do exist:

* **The surface** — ``conversationType``, which says where the person was when
  they asked: Copilot Chat at work, Copilot Chat on the web, inside an Office
  app, Cowork, Copilot tasks. This is a property of the conversation and is as
  close to "where it's used" as the data gets.
* **Where the person works** — ``officeLocation`` and ``country`` from the
  directory. This is where the *person sits*, not where the session came from:
  somebody in the Melbourne office shows under Melbourne whether they asked
  from the office, from home or from an airport. The page says so in those
  words; a map-shaped chart with no caveat would be a lie told in a legend.
* **The language of the prompt** — ``locale`` on each message, which is the
  Copilot client's own display language.

Like the rest of :mod:`api.usage` this counts **every** Copilot app, and reads
no prompt wording, so none of it goes through :mod:`api.redact`.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import case, distinct, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from api.metrics import _iso, _pct
from api.usage import (
    AppFilter,
    _app_query,
    _message_query,
    never_blank,
    rollup,
)
# The surface names, and the tidy-up applied to one we have no words for, moved
# to shared/ when the Conversations page started labelling a single row with
# them (phase 7b). Re-exported here: this page is still where surfaces are read
# from, and `NO_SURFACE` reads as part of this module to everything that imports
# it.
from shared.copilot_apps import (  # noqa: F401
    CONVERSATION_TYPE_NAMES,
    NO_SURFACE,
    pretty_surface,
)
from shared.db import gather_reads
# One table of language names, in shared/ because the coaching gate names a
# language too (``shared.language``). Re-exported here: this page is where the
# names are read from, and two tables holding one meaning is how a product ends
# up calling the same tag two different things.
from shared.language import LANGUAGE_NAMES, language_name  # noqa: F401
from shared.models import Conversation, EntraUser, Message

#: Said in full on the page, so the label can be short.
NO_OFFICE = "No office recorded"
NO_COUNTRY = "No country recorded"
NO_LANGUAGE = "Not recorded"

#: The surface a conversation happened on, as a label that is never null.
#:
#: Built in SQL rather than mapped afterwards in Python because the people
#: count is a ``COUNT(DISTINCT user_id)``: folded together after the fact, one
#: person using two surfaces that share a label would be counted twice.
SURFACE_LABEL = case(
    (func.coalesce(func.trim(Conversation.conversation_type), "") == "", NO_SURFACE),
    *[
        (func.lower(func.trim(Conversation.conversation_type)) == raw, name)
        for raw, name in CONVERSATION_TYPE_NAMES.items()
    ],
    # An unmeasured value keeps its own name, like an unknown app does
    # (``shared/copilot_apps.py``): a surface Microsoft adds should appear under
    # an unfamiliar label rather than vanish into Unknown. Lower-cased so two
    # spellings of the same new surface are one group — the measured values
    # above are matched case-insensitively and this has to behave the same way,
    # or "Word" and "word" become two rows that each count the same people.
    # :func:`pretty_surface` is what makes it readable, after the grouping.
    else_=func.lower(func.trim(Conversation.conversation_type)),
)

#: The prompt's language tag, lower-cased for grouping; ``""`` when absent.
LOCALE_KEY = func.coalesce(
    func.nullif(func.trim(func.lower(Message.locale)), ""), ""
)

def pretty_tag(tag: str) -> str:
    """``en-gb`` → ``en-GB``, ``zh-hans`` → ``zh-Hans``.

    Tidied for reading, not reinterpreted: a two-letter subtag is a region and
    conventionally upper case, a four-letter one is a script and title case,
    and anything else is left exactly as the client sent it.
    """
    parts = tag.split("-")
    out = [parts[0].lower()]
    for part in parts[1:]:
        if len(part) == 2:
            out.append(part.upper())
        elif len(part) == 4:
            out.append(part.capitalize())
        else:
            out.append(part)
    return "-".join(out)


async def _surfaces(session: AsyncSession, f: AppFilter) -> list[dict[str, Any]]:
    """Each surface's totals, with no share of the whole worked out yet.

    The share is left to the caller because the whole it is a share *of* comes
    from a different query, and the page now runs that one at the same time as
    this one rather than before it (:func:`shared.db.gather_reads`) — so at the
    moment these rows are built, nobody knows the total yet.
    """
    from api.observed_usage import active
    if await active(session):
        return await _observed_surfaces(session, f)
    # Counted in two passes, for the reason set out under *counting distinct
    # people without sorting the whole tenant* in :mod:`api.usage`.
    grain = (
        _app_query(
            f,
            SURFACE_LABEL.label("surface"),
            Conversation.user_id.label("user_id"),
            func.count().label("conversations"),
            func.coalesce(func.sum(Conversation.prompt_count), 0).label("prompts"),
            func.min(Conversation.conversation_date).label("first_date"),
            func.max(Conversation.conversation_date).label("last_date"),
        )
        .group_by(SURFACE_LABEL, Conversation.user_id)
        .subquery()
    )
    rows = (
        await session.execute(
            select(
                grain.c.surface,
                func.sum(grain.c.conversations).label("conversations"),
                func.coalesce(func.sum(grain.c.prompts), 0).label("prompts"),
                func.count(distinct(grain.c.user_id)).label("people"),
                func.min(grain.c.first_date).label("first_date"),
                func.max(grain.c.last_date).label("last_date"),
            )
            .select_from(grain)
            .group_by(grain.c.surface)
        )
    ).all()
    out = [
        {
            "surface": pretty_surface(str(r.surface or NO_SURFACE)),
            "conversations": int(r.conversations or 0),
            "prompts": int(r.prompts or 0),
            "people": int(r.people or 0),
            "first_date": _iso(r.first_date),
            "last_date": _iso(r.last_date),
        }
        for r in rows
    ]
    out.sort(key=lambda x: (-x["conversations"], x["surface"]))
    return out


async def _languages(session: AsyncSession, f: AppFilter) -> list[dict[str, Any]]:
    """Prompts by the language the Copilot client was set to.

    One row per tag as sent, named rather than merged: two tags that share a
    language ("en-GB" and "en-US") stay separate rows, because merging them
    after the fact would double-count a person who used both.
    """
    from api.observed_usage import active
    if await active(session):
        return await _observed_languages(session, f)
    # The slowest statement in the product before this: one row per prompt
    # message in the tenant, sorted, because of the one distinct count. Two
    # passes instead — see *counting distinct people without sorting the whole
    # tenant* in :mod:`api.usage`.
    grain = (
        _message_query(
            f,
            LOCALE_KEY.label("locale"),
            Conversation.user_id.label("user_id"),
            func.count().label("prompts"),
        )
        .where(Message.kind == "prompt")
        .group_by(LOCALE_KEY, Conversation.user_id)
        .subquery()
    )
    rows = (
        await session.execute(
            select(
                grain.c.locale,
                func.sum(grain.c.prompts).label("prompts"),
                func.count(distinct(grain.c.user_id)).label("people"),
            )
            .select_from(grain)
            .group_by(grain.c.locale)
        )
    ).all()
    total = sum(int(r.prompts or 0) for r in rows)
    out = [
        {
            "locale": pretty_tag(str(r.locale)) if r.locale else None,
            "language": language_name(str(r.locale)) if r.locale else NO_LANGUAGE,
            "prompts": int(r.prompts or 0),
            "people": int(r.people or 0),
            "share_pct": _pct(int(r.prompts or 0), total),
        }
        for r in rows
    ]
    out.sort(key=lambda x: (-x["prompts"], x["language"]))
    return out


async def _summary_row(session: AsyncSession, f: AppFilter) -> Any:
    """Conversations, people and prompts across the whole selection, as one row.

    Counted per person first and summed afterwards, for the reason set out
    under *counting distinct people without sorting the whole tenant* in
    :mod:`api.usage`.
    """
    from api.observed_usage import active, prompt_population
    if await active(session):
        p = prompt_population(f, usage_rules=False)
        return (await session.execute(select(
            func.count(distinct(p.c.conversation_id)).label("conversations"),
            func.count(distinct(p.c.user_id)).label("people"), func.count().label("prompts")))).one()
    per_person = (
        _app_query(
            f,
            Conversation.user_id.label("user_id"),
            func.count().label("conversations"),
            func.coalesce(func.sum(Conversation.prompt_count), 0).label("prompts"),
        )
        .group_by(Conversation.user_id)
        .subquery()
    )
    return (
        await session.execute(
            select(
                func.coalesce(func.sum(per_person.c.conversations), 0).label(
                    "conversations"
                ),
                func.count(distinct(per_person.c.user_id)).label("people"),
                func.coalesce(func.sum(per_person.c.prompts), 0).label("prompts"),
            ).select_from(per_person)
        )
    ).one()


def _counted(rows: list[dict[str, Any]], key: str, missing: str) -> int:
    """How many groups in a rollup are a real group somebody used Copilot in."""
    return len([r for r in rows if r["conversations"] > 0 and r[key] != missing])


def _missing(rows: list[dict[str, Any]], key: str, missing: str) -> int:
    """Conversations by people the directory has no value for."""
    return sum(r["conversations"] for r in rows if r[key] == missing)


async def where_used(session: AsyncSession, *, f: AppFilter) -> dict[str, Any]:
    """Everything the Where it's used page shows.

    The coverage figures in ``summary`` are not padding: an office table is
    only as good as the directory behind it, and a tenant where half the
    directory has no ``officeLocation`` needs to be told that on the page
    rather than left to read a confident-looking table of the other half.
    """
    # Five questions, none of which needs another's answer, so the page waits
    # for the slowest rather than the sum of all five (issue #93). The one
    # apparent dependency is not a real one: ``_surfaces`` used to be handed the
    # conversation total so it could work out each surface's share, and that
    # share is now worked out below, from two numbers this function already has.
    row, surfaces, offices, countries, languages = await gather_reads(
        session,
        lambda s: _summary_row(s, f),
        lambda s: _surfaces(s, f),
        lambda s: rollup(
            s, f, never_blank(EntraUser.office_location, unknown=NO_OFFICE), key="office"
        ),
        lambda s: rollup(
            s, f, never_blank(EntraUser.country, unknown=NO_COUNTRY), key="country"
        ),
        lambda s: _languages(s, f),
    )
    conversations = int(row.conversations or 0)
    for s in surfaces:
        s["share_pct"] = _pct(s["conversations"], conversations)

    without_office = _missing(offices, "office", NO_OFFICE)
    # Country gets its own coverage figure rather than borrowing the office
    # one. They are different directory fields and they are filled in to
    # different degrees — a tenant can have every office set and half the
    # countries blank — so a country table captioned with the office coverage
    # would hide its own gap behind a reassuring number.
    without_country = _missing(countries, "country", NO_COUNTRY)
    prompts_with_language = sum(
        r["prompts"] for r in languages if r["language"] != NO_LANGUAGE
    )
    prompts_total = sum(r["prompts"] for r in languages)

    return {
        "summary": {
            "conversations": conversations,
            "people": int(row.people or 0),
            "prompts": int(row.prompts or 0),
            "surfaces": len([s for s in surfaces if s["surface"] != NO_SURFACE]),
            "offices": _counted(offices, "office", NO_OFFICE),
            "countries": _counted(countries, "country", NO_COUNTRY),
            "languages": len([r for r in languages if r["language"] != NO_LANGUAGE]),
            "conversations_without_office": without_office,
            "office_coverage_pct": _pct(
                conversations - without_office, conversations
            ),
            "conversations_without_country": without_country,
            "country_coverage_pct": _pct(
                conversations - without_country, conversations
            ),
            # Counted from the messages, not from the conversation totals above:
            # the two are built from different rows, and a coverage percentage
            # that mixed them would move whenever they disagreed.
            "prompts_counted": prompts_total,
            "prompts_with_language": prompts_with_language,
            "language_coverage_pct": _pct(prompts_with_language, prompts_total),
            "busiest_surface": surfaces[0]["surface"] if surfaces else None,
        },
        "surfaces": surfaces,
        "offices": offices,
        "countries": countries,
        "languages": languages,
    }


async def _observed_surfaces(session, f):
    from api.observed_usage import prompt_population
    p = prompt_population(f, usage_rules=False)
    surface = case((func.coalesce(func.trim(p.c.conversation_type), "") == "", NO_SURFACE),
        *[(func.lower(func.trim(p.c.conversation_type)) == raw, name) for raw, name in CONVERSATION_TYPE_NAMES.items()],
        else_=func.lower(func.trim(p.c.conversation_type)))
    rows = [dict(r) for r in (await session.execute(select(surface.label("surface"),
        func.count(distinct(p.c.conversation_id)).label("conversations"), func.count().label("prompts"),
        func.count(distinct(p.c.user_id)).label("people"), func.min(p.c.day).label("first_date"),
        func.max(p.c.day).label("last_date")).group_by(surface))).mappings()]
    for row in rows:
        row["surface"] = pretty_surface(row["surface"])
    return sorted(rows, key=lambda r: (-r["conversations"], r["surface"]))


async def _observed_languages(session, f):
    from api.observed_usage import prompt_population
    p = prompt_population(f, usage_rules=False)
    locale = func.lower(func.coalesce(p.c.locale, ""))
    rows = [dict(r) for r in (await session.execute(select(locale.label("locale"), func.count().label("prompts"),
        func.count(distinct(p.c.user_id)).label("people")).where(p.c.history.is_(True))
        .group_by(locale))).mappings()]
    total = sum(r["prompts"] for r in rows)
    for row in rows:
        row["language"] = language_name(row["locale"]) if row["locale"] else NO_LANGUAGE
        row["share_pct"] = _pct(row["prompts"], total)
        row["locale"] = pretty_tag(row["locale"]) if row["locale"] else None
    return sorted(rows, key=lambda r: (-r["prompts"], r["language"]))
