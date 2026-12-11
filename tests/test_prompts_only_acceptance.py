"""The three things prompts-only has to get right that nothing else checks.

Each one guards a different kind of damage, and none of them is covered by the
unit tests of the pieces involved:

1. **The bill.** Between the deploy and an approved cleanup — which may be days
   — every stored judgement's input hash is stale, because the judge prompts
   moved. An ordinary worker run in that window must re-judge nothing, must
   still judge anything new, and must be re-openable deliberately. Getting this
   wrong spends a tenant's model budget on answers already paid for.

2. **The quarantine.** A sound reference saying an interaction was *not* a
   prompt invalidates that identity, and it has to do so whichever source
   arrived first. In production audit evidence routinely lands before History.

3. **The envelope.** The retained-envelope filter decides per interaction, so a
   payload that is a whole Graph *page* rather than one interaction is not a
   prompt and must not be stored — not stored-with-the-replies-removed, not
   stored at all. A page carrying a reply that got written because the filter
   looked at the wrapper is exactly the leak this product is correcting.

Every fixture here is invented (``docs/implementation/07-privacy-and-data.md``:
no real tenant data in tests). ``FICTIONAL_REPLY_CANARY`` stands in for reply
wording, so an assertion can say "this string is nowhere in the database"
rather than "the shape looks right".
"""
from __future__ import annotations

import json
from datetime import timedelta

import pytest
from sqlalchemy import func, select

from api import metrics
from api.redact import for_org_viewer
from shared.db import SessionLocal
from shared.models import ConversationAnalysis, Message, UsageCandidate, UsageSourceRecord
from shared.prompt_only import NOT_PROMPT, is_prompt_envelope, retained_envelopes
from worker import analysis
from worker.analysis import run_analysis
from worker.derive import derive_all
from worker.usage_reconcile import rebuild
from tests.test_analysis import FakeProvider, _ready
from tests.test_derive import NOW, _task
from tests.test_dual_source_usage import audit, facts, history, put, seed_account

#: Stands in for wording Copilot sent back. Fictional, and deliberately a
#: string no real payload would contain, so "not in the database" is a sound
#: assertion rather than a coincidence.
CANARY = "FICTIONAL_REPLY_CANARY"


# --- 1. the bill: a judgement made the old way is held, not re-sent ----------------
async def _mark_everything_legacy(session) -> int:
    """Put the stored judgements into the state migration 0033 leaves them in.

    Two things, both of which the migration and the version bump really do: the
    marker on every row, and a stale ``input_hash``, because
    ``PROMPT_VERSIONS`` moved when the outcome question came out of the judge
    prompt. The stale hash is the point — without the marker these rows would
    all look like changed tasks and go straight back to the model.
    """
    rows = (await session.execute(select(ConversationAnalysis))).scalars().all()
    for row in rows:
        row.legacy_basis = analysis.LEGACY_BASIS
        row.input_hash = "stale-under-the-old-judge-prompt"
    await session.commit()
    return len(rows)


async def test_a_judgement_made_the_old_way_is_held_and_costs_nothing(session):
    await _ready(session)
    await run_analysis(SessionLocal, provider=FakeProvider(), model="m")
    marked = await _mark_everything_legacy(session)
    assert marked == 4

    fake = FakeProvider()
    stats = await run_analysis(SessionLocal, provider=fake, model="m")
    # The assertion that matters is the empty call list, not the counters: a
    # held task that still reached the provider has already cost the money.
    assert fake.calls == []
    assert stats["analysed"] == 0 and stats["unchanged"] == marked

    # And held means untouched, not blanked. The score is the person's own
    # brief being judged, so it stands, and the marker stays so the screen can
    # say what the wording was read from.
    row = await session.get(ConversationAnalysis, "typed", populate_existing=True)
    assert row.legacy_basis == analysis.LEGACY_BASIS
    assert row.delegation_score == 7 and row.summary == "A summary."


async def test_the_hold_does_not_stop_a_conversation_nobody_has_judged(session):
    """The hold is about re-judging, so new work must still go through.

    A hold that also stopped new conversations would read as a working
    deployment that silently stopped analysing anything — the worst available
    failure, because nothing reports it.
    """
    await _ready(session)
    await run_analysis(SessionLocal, provider=FakeProvider(), model="m")
    held = await _mark_everything_legacy(session)

    await _task(session, "later", "alice", NOW - timedelta(days=1),
                "Draft the risk register and send it to the board.")
    await session.commit()
    await derive_all(session, now=NOW)

    fake = FakeProvider()
    stats = await run_analysis(SessionLocal, provider=fake, model="m")
    assert len(fake.calls) == 1 and stats["analysed"] == 1
    assert stats["unchanged"] == held

    fresh = await session.get(ConversationAnalysis, "later", populate_existing=True)
    # Judged from prompts alone, so it carries no marker — which is what makes
    # the marker mean something on the rows that do.
    assert fresh is not None and fresh.legacy_basis is None and fresh.status == "ok"


async def test_an_administrator_asking_again_reopens_a_held_judgement(session):
    await _ready(session)
    await run_analysis(SessionLocal, provider=FakeProvider(), model="m")
    held = await _mark_everything_legacy(session)

    fake = FakeProvider()
    stats = await run_analysis(SessionLocal, provider=fake, model="m", force=True)
    assert len(fake.calls) == held and stats["analysed"] == held

    rows = (await session.execute(select(ConversationAnalysis))).scalars().all()
    # Re-judged from prompts alone, so the marker is cleared — by the row
    # builder, on every row it writes, rather than by anything that has to
    # remember to. A row still claiming it was judged with a reply visible
    # after being judged without one would be a false statement on screen.
    assert all(r.legacy_basis is None for r in rows)
    assert all(r.outcome is None and r.outcome_reason is None for r in rows)


async def test_the_rejudge_setting_reopens_every_held_judgement(session, monkeypatch):
    """``ANALYSIS_REJUDGE_LEGACY`` is the deliberate, whole-tenant version.

    It exists so somebody who has decided to pay for a clean re-judgement can
    have one without passing ``force`` to each task, and it defaults to false
    so that nobody gets one by accident.
    """
    await _ready(session)
    await run_analysis(SessionLocal, provider=FakeProvider(), model="m")
    held = await _mark_everything_legacy(session)

    assert analysis.settings.analysis_rejudge_legacy is False
    monkeypatch.setattr(analysis.settings, "analysis_rejudge_legacy", True)
    fake = FakeProvider()
    stats = await run_analysis(SessionLocal, provider=fake, model="m")
    assert len(fake.calls) == held and stats["analysed"] == held


# --- 2. the quarantine: either arrival order ---------------------------------------
@pytest.mark.parametrize("order", [("history", "audit"), ("audit", "history")])
async def test_a_not_prompt_reference_quarantines_the_identity_in_either_order(session, order):
    """Audit says this interaction was not a prompt; History says it was.

    One of them is wrong and nothing here can establish which, so the identity
    is quarantined rather than counted. The existing coverage only ever feeds
    History first; in production the audit log routinely lands first, and a
    quarantine that depended on arrival order would quietly admit those.
    """
    await seed_account(session)
    records = {"history": [history()], "audit": [audit(flag=False)]}
    for source in order:
        await put(session, source, records[source])

    revision = await rebuild(SessionLocal, chunk=1)
    row = (await facts(session, revision))[0]
    assert not row.valid and row.reason == "conflicting_types"

    # The disagreeing reference is recorded as "not a prompt", never as a
    # response: it is an opaque id and a flag, and this product stores no
    # response records (``shared.prompt_only.NOT_PROMPT``).
    kinds = set((await session.scalars(select(UsageCandidate.kind))).all())
    assert kinds == {"prompt", NOT_PROMPT}
    assert "response" not in kinds
    # Quarantined, not deleted: the prompt's own wording is still retained,
    # because a user prompt is what this product keeps.
    assert row.content_available


# --- 3. the envelope: a page is not an interaction ---------------------------------
async def test_a_whole_graph_page_is_not_stored_as_a_prompt_envelope(session):
    """The filter decides per interaction, so a page fails closed.

    ``is_prompt_envelope`` asks one question — is this interaction a
    ``userPrompt`` — and a page has no ``interactionType`` of its own, so the
    answer is no and the whole thing is refused. That is the correct outcome
    rather than an awkward one: a page stored with its replies pruned would
    still be a payload whose shape nobody has reviewed, and the pruning would
    be the only thing standing between the reply and the database.
    """
    await seed_account(session)
    page = {
        "@odata.context": "https://graph.microsoft.example/$metadata#interactions",
        "@odata.nextLink": "https://graph.microsoft.example/interactions?$skip=2",
        "value": [history(), history("m2", kind="aiResponse", text=CANARY)],
    }
    assert is_prompt_envelope(page) is False
    assert retained_envelopes([page]) == []

    await put(session, "history", [page])
    assert await session.scalar(select(func.count()).select_from(UsageSourceRecord)) == 0
    assert await session.scalar(select(func.count()).select_from(Message)) == 0


async def test_no_stored_envelope_wraps_a_page_or_hides_a_reply_inside_it(session):
    """The invariant, asserted over everything actually in the table.

    A prompt envelope assembled somewhere other than Graph — an import, a
    replay, a hand-built payload — can carry a reply nested inside it. The
    envelope is kept, because it *is* a prompt; the nested non-prompt comes
    out. Checked by reading every stored payload back and searching it, rather
    than by checking the shape of the one that was just written.
    """
    await seed_account(session)
    nested = history()
    nested["precedingInteraction"] = history("m2", kind="aiResponse", text=CANARY)
    nested["thread"] = {"interactions": [history("m3", kind="aiResponse", text=CANARY)]}
    await put(session, "history", [nested, history("m4")])
    await put(session, "audit", [audit()])

    stored = list((await session.scalars(select(UsageSourceRecord.payload))).all())
    assert len(stored) == 3
    for payload in stored:
        blob = json.dumps(payload)
        assert CANARY not in blob, "reply wording reached a stored envelope"
        assert "aiResponse" not in blob, "a non-prompt interaction reached a stored envelope"
        # And none of them is a page: a stored envelope is one interaction, so
        # there is no list of interactions for a reply to be added back into.
        assert "value" not in payload and "@odata.nextLink" not in payload

    # The prompt itself survived all of that, which is the other half of the
    # claim — this is a filter, not a refusal to collect.
    assert await session.scalar(select(func.count()).select_from(UsageSourceRecord)) == 3


# --- 4. the published contract: the marker is a key, never an absence -------------
async def test_the_marker_is_published_as_null_rather_than_left_out(session):
    """Present with ``null`` on every judgement the screens read.

    The page reads the marker fail-closed, because the alternative failed open:
    an unrecognised value used to be treated as "judged from the prompt alone",
    which is the one reading that must never be guessed. So a row that OMITS the
    key is indistinguishable from a row nobody recorded, and the page withholds
    the coaching tip and the rewritten brief.

    That makes a missing key a silent loss of the two things a person comes to
    this screen for — which is why this asserts the presence of the key and not
    just its value, and why it checks the redacted copy as well: the
    organisation endpoints hand their payload through :mod:`api.redact` on the
    way out, and a key dropped there is as absent as one never published.
    """
    await _ready(session)
    await run_analysis(SessionLocal, provider=FakeProvider(), model="m")

    detail = await metrics.task_detail(session, "typed")
    assert detail["analysis"]["status"] == "ok"
    assert "legacy_basis" in detail["analysis"]
    assert detail["analysis"]["legacy_basis"] is None

    mine = await metrics.personal_analysis(session, "alice")
    assert mine["recent"], "no recent rows, which would make the next line vacuous"
    assert all("legacy_basis" in row for row in mine["recent"])
    assert all(row["legacy_basis"] is None for row in mine["recent"])

    await _mark_everything_legacy(session)

    marked = await metrics.task_detail(session, "typed")
    assert marked["analysis"]["legacy_basis"] == analysis.LEGACY_BASIS == "response_visible"
    again = await metrics.personal_analysis(session, "alice")
    assert {row["legacy_basis"] for row in again["recent"]} == {analysis.LEGACY_BASIS}

    # Through the organisation viewer's redaction, where the prose beside it is
    # blanked and the marker still has to arrive.
    locked = for_org_viewer(marked["analysis"], can_read_prompts=False)
    assert locked["legacy_basis"] == analysis.LEGACY_BASIS
    assert locked["better_prompt"] is None
