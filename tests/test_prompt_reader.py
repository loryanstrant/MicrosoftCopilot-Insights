"""Reading other people's prompt text is its own permission (issue #4).

The organisation view shows scores, labels and summaries; the prompt-reader group
adds the wording and text search. The stronger rewritten brief never appears on
an organisation page, whatever the role.

Issue #19 (``docs/specs/access-model.md``) changed what withholding looks like:
hidden wording comes back null rather than as a stand-in string, the
``text_hidden`` flag is present either way, and the counts that say how big the
hidden conversation is come back to everyone.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
from asgi_lifespan import LifespanManager

from api.auth import create_access_token
from api.redact import for_org_viewer
from shared.db import SessionLocal
from shared.models import (
    AppConfig, EntraUser, Finding, Message, MessageAnalysis, Conversation, ConversationAnalysis,
)

ORG = "org-group"
READERS = "reader-group"
SECRET_WORDING = "Draft the redundancy letters for the Perth team"
BETTER = "Draft letters for the Perth team, covering Jo's 14 reports"
T0 = datetime(2026, 11, 10, 9, 0, tzinfo=timezone.utc)
# Assembled rather than written out, so this file can scan the repo for the
# string it is asserting the absence of without matching itself.
OLD_STAND_IN = "Prompt text" + " hidden"
#: One of ``worker/derive.py``'s seven fixed headings — nobody's wording.
FINDING_HEADLINE = "Tasks left waiting for an approval"


# --- the redaction on its own ---------------------------------------------
def test_wording_is_hidden_from_organisation_viewers() -> None:
    payload = {"rows": [{"title": SECRET_WORDING, "score": 7}], "messages": [{"text": "x"}]}
    out = for_org_viewer(payload, can_read_prompts=False)
    # Null, not a stand-in string: nothing in the payload pretends to be text
    # somebody typed.
    assert out["rows"][0] == {"title": None, "score": 7}
    assert out["messages"][0]["text"] is None
    assert out["text_hidden"] is True
    assert OLD_STAND_IN not in str(out)


def test_prompt_readers_see_wording_but_never_the_rewritten_brief() -> None:
    payload = {"recent": [{"title": SECRET_WORDING, "better_prompt": "Mine", "coaching_tip": "Tip"}]}
    out = for_org_viewer(payload, can_read_prompts=True)
    assert out["recent"][0]["title"] == SECRET_WORDING
    assert out["recent"][0]["better_prompt"] is None
    assert out["recent"][0]["coaching_tip"] == "Tip"
    assert out["text_hidden"] is False


def test_an_opportunitys_example_briefs_are_wording() -> None:
    """They are up to three people's verbatim opening prompts.

    They sit in an opportunity's ``evidence`` — a JSON blob whose other keys
    are counts — which is why the walk has to go to any depth rather than
    looking at the top level. ``/metrics/opportunities`` was returning them to
    organisation viewers without the role, unredacted, while every other page
    withheld the same text.
    """
    payload = {"items": [{"opportunity": {"evidence": {
        "people": 4,
        "example_briefs": [SECRET_WORDING, "Summarise the Perth consultation notes"],
    }}}]}
    out = for_org_viewer(payload, can_read_prompts=False)
    evidence = out["items"][0]["opportunity"]["evidence"]
    assert evidence["example_briefs"] is None
    # The counts around them are evidence, not wording, and stay.
    assert evidence["people"] == 4
    assert SECRET_WORDING not in str(out)
    kept = for_org_viewer(payload, can_read_prompts=True)
    assert kept["items"][0]["opportunity"]["evidence"]["example_briefs"][0] == SECRET_WORDING


def test_a_levers_quote_is_wording_but_a_findings_evidence_is_not() -> None:
    """Issue #17: each lever's judgement keeps the words that covered it.

    ``worker/brief_quality.py`` asks the model to quote the part of the brief
    that covered a lever, and ``read_levers`` stores it inside ``lever_detail``
    beside the reason, the three checks and the tip — nested two levels down, so
    this is another case the walk has to reach. It is named ``quote`` and not
    ``evidence`` on purpose: a finding's and an opportunity's ``evidence`` are
    counts an organisation viewer is meant to see, and one field name must not
    mean both. Named ``evidence`` it would have reached an organisation viewer
    without the role, because that name cannot be added to the wording list.
    """
    payload = {
        "analysis": {
            "score": 6,
            "lever_detail": {
                "goal": {
                    "applies": True,
                    "reason": "The task could not be done without one.",
                    "quote": SECRET_WORDING,
                    "present": True,
                    "specific": False,
                    "actionable": False,
                    "tip": "Say which team and by when.",
                },
                "sources": {"applies": False, "reason": "Nothing turned on it.", "quote": ""},
            },
        },
        "findings": [{"headline": FINDING_HEADLINE, "evidence": {"tasks": 3}}],
    }
    out = for_org_viewer(payload, can_read_prompts=False)
    goal = out["analysis"]["lever_detail"]["goal"]
    assert goal["quote"] is None
    assert SECRET_WORDING not in str(out)
    # The judgement around the quote is not wording: it is the model's reasoning
    # and the ratings behind the score, which the organisation view exists to show.
    assert goal["reason"] == "The task could not be done without one."
    assert (goal["present"], goal["specific"]) == (True, False)
    assert goal["tip"] == "Say which team and by when."
    assert out["analysis"]["score"] == 6
    # And a finding's evidence, which shares neither the name nor the meaning,
    # survives for a viewer without the role.
    assert out["findings"][0]["evidence"] == {"tasks": 3}
    kept = for_org_viewer(payload, can_read_prompts=True)
    assert kept["analysis"]["lever_detail"]["goal"]["quote"] == SECRET_WORDING


def test_the_cost_reports_ranked_schedules_are_wording() -> None:
    """``cost_report`` ranks the priciest schedules and keeps their briefs.

    It copies ``brief`` straight out of ``schedules_list`` (``api/metrics.py``),
    so the Costs page carried the same verbatim text ``/metrics/schedules``
    withholds. Confirmed against a running instance before it was fixed: an
    account with ``can_read_prompts`` false got 5 of 5 briefs in full.
    """
    payload = {
        "total_credits": 412.0,
        "schedules": [
            {"schedule_id": "s1", "brief": SECRET_WORDING, "runs": 12, "credits": 88.0},
            {"schedule_id": "s2", "brief": "Summarise the Perth consultation notes", "runs": 4,
             "credits": 9.0},
        ],
    }
    out = for_org_viewer(payload, can_read_prompts=False)
    assert [s["brief"] for s in out["schedules"]] == [None, None]
    assert out["text_hidden"] is True
    # What a schedule cost and how often it ran is not what it said, so it stays.
    assert out["schedules"][0]["runs"] == 12 and out["total_credits"] == 412.0
    assert SECRET_WORDING not in str(out)
    kept = for_org_viewer(payload, can_read_prompts=True)
    assert kept["schedules"][0]["brief"] == SECRET_WORDING


def test_a_heading_nobody_typed_is_not_wording() -> None:
    """Over-redaction is the same bug as a leak, pointing the other way.

    A ``title`` key is always a person's opening prompt, truncated. A finding's
    heading is one of seven fixed labels from ``worker/derive.py`` and an
    opportunity's is a model-written, de-identified phrase the spec says an
    organisation viewer is meant to see (``docs/specs/access-model.md``, the
    organisation role). Both were called ``title``, so both were nulled, and
    the pages drew a lock over a heading while printing the system-written
    sentence underneath it. They are ``headline`` now, so the field-name rule
    stays true and the redaction leaves them alone.
    """
    payload = {
        "findings": [{"headline": FINDING_HEADLINE, "detail": "1 task stalled.", "weight": 1}],
        "items": [{"opportunity": {"headline": "One shared weekly inbox review",
                                   "proposal": "Build it once.", "title": SECRET_WORDING}}],
    }
    out = for_org_viewer(payload, can_read_prompts=False)
    assert out["findings"][0]["headline"] == FINDING_HEADLINE
    assert out["findings"][0]["detail"] == "1 task stalled."
    assert out["items"][0]["opportunity"]["headline"] == "One shared weekly inbox review"
    assert out["items"][0]["opportunity"]["proposal"] == "Build it once."
    # And a real ``title`` beside them is still withheld.
    assert out["items"][0]["opportunity"]["title"] is None


def test_lists_and_missing_values() -> None:
    # A list response carries the flag on every row: there is no envelope to
    # put it in, and a page must never infer "not hidden" from a missing key.
    assert for_org_viewer([{"brief": "b"}, {"brief": None}], can_read_prompts=False) == [
        {"brief": None, "text_hidden": True},
        {"brief": None, "text_hidden": True},
    ]
    assert for_org_viewer([{"brief": "b"}], can_read_prompts=True) == [
        {"brief": "b", "text_hidden": False},
    ]


# --- through the API ------------------------------------------------------
@pytest_asyncio.fixture
async def client(monkeypatch):
    import api.oidc as oidc
    from api.main import app

    members = {ORG: {"org-oid", "reader-oid"}, READERS: {"reader-oid", "reader-only-oid"}}

    async def _member(principal, group_id, session):
        return principal.object_id in members.get(group_id, set())

    monkeypatch.setattr(oidc, "is_group_member", _member)
    async with SessionLocal() as s:
        s.add(AppConfig(id=1, org_view_group_id=ORG, prompt_reader_group_id=READERS))
        s.add(EntraUser(user_id="author", upn="author@strantheavy.example", display_name="Author"))
        # ``response_count`` is left unset rather than filled with a 0 or a 1:
        # nobody counted a reply, because no reply is stored
        # (``docs/specs/prompts-only-retention.md``), and "unavailable" is NULL,
        # never a fabricated figure.
        s.add(Conversation(conversation_id="t1", user_id="author", started_at=T0, conversation_date=T0.date(),
                   prompt_count=1, first_prompt_id="1", is_cowork=True))
        s.add(Message(conversation_id="t1", message_id="1", user_id="author", kind="prompt",
                      created_at=T0, text=SECRET_WORDING, text_length=len(SECRET_WORDING),
                      word_count=len(SECRET_WORDING.split())))
        # The per-lever judgement quotes the brief, so the row carries one: an
        # empty ``lever_detail`` would let the endpoint tests below pass without
        # the nested quote ever being in the response to redact.
        s.add(ConversationAnalysis(conversation_id="t1", status="ok", scored=True, delegation_score=7,
                           use_case="Redundancy letters", coaching_tip="Say who it is for",
                           better_prompt=BETTER, framework_version=1, levers_applied=1, goal=1,
                           lever_detail={"goal": {
                               "applies": True, "reason": "The task needed one.",
                               "quote": SECRET_WORDING, "present": True, "specific": False,
                               "actionable": False, "tip": "Say which team."}}))
        # The governance judgement of that brief. It is the whole point of the
        # test below that this survives the redaction the wording does not.
        s.add(MessageAnalysis(conversation_id="t1", message_id="1", prompt_index=0,
                              sentiment="neutral", category="draft", name_confidence=9,
                              sensitive_confidence=8, profanity_confidence=1))
        # A finding, so the organisation endpoints are exercised with a row in
        # them rather than an empty list. Its heading and detail are written by
        # ``worker/derive.py``, not by a person, and both must survive.
        s.add(Finding(finding_id="f1", kind="stalled", severity="low", user_id="author",
                      conversation_id="t1", title=FINDING_HEADLINE,
                      detail="1 task asked for an approval that was never answered.",
                      suggestion="Approve or cancel pending requests.", weight=1,
                      evidence={"tasks": ["t1"]}))
        await s.commit()
    async with LifespanManager(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            yield c


def _as(oid: str) -> dict[str, str]:
    token = create_access_token(f"{oid}@strantheavy.example", "viewer", oid=oid, upn=f"{oid}@strantheavy.example")
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_auth_me_reports_the_permission(client):
    assert (await client.get("/auth/me", headers=_as("org-oid"))).json()["can_read_prompts"] is False
    assert (await client.get("/auth/me", headers=_as("reader-oid"))).json()["can_read_prompts"] is True
    # The reader group on its own adds nothing: it needs the organisation view.
    me = (await client.get("/auth/me", headers=_as("reader-only-oid"))).json()
    assert me["can_read_prompts"] is False and me["can_view_org"] is False


@pytest.mark.asyncio
async def test_organisation_viewer_sees_no_wording(client):
    h = _as("org-oid")
    detail = (await client.get("/metrics/tasks/t1", headers=h)).json()
    assert SECRET_WORDING not in str(detail)
    assert all(m["text"] is None for m in detail["messages"])
    assert detail["text_hidden"] is True
    table = (await client.get("/metrics/tasks", headers=h)).json()
    assert SECRET_WORDING not in str(table)
    assert table[0]["title"] is None and table[0]["text_hidden"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize("oid", ["org-oid", "reader-oid"])
async def test_a_prompts_governance_flags_survive_without_the_role(client, oid):
    """Issue #17: a flag names nobody, so it is not wording.

    "This prompt looked like it named someone" is three integers and an enum.
    Withholding it would leave a governance reviewer — who is exactly the person
    given organisation access without the prompt reader role — with a locked
    panel and no idea a brief had been flagged at all, which is the one thing
    they are there to see. The wording behind it stays hidden either way, so
    both halves are asserted here rather than only the one that leaks.
    """
    detail = (await client.get("/metrics/tasks/t1", headers=_as(oid))).json()
    judged = [m for m in detail["messages"] if m["judgement"]]
    assert len(judged) == 1
    j = judged[0]["judgement"]
    assert j["contains_name"] is True and j["contains_sensitive_info"] is True
    assert j["contains_profanity"] is False
    assert j["confidence"] == {"name": 9, "sensitive_info": 8, "profanity": 1}
    assert (j["category"], j["sentiment"]) == ("draft", "neutral")
    # And none of that brought the words back with it.
    if oid == "org-oid":
        assert SECRET_WORDING not in str(detail)
        assert judged[0]["text"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize("oid", ["org-oid", "reader-oid"])
async def test_a_findings_heading_survives_for_both_roles(client, oid):
    """Through the API, with a real row: the heading is not withheld.

    The unit test above pins the mechanism; this pins the endpoint, because the
    bug was that the endpoint's row reached ``for_org_viewer`` with the field
    named ``title``. Without a seeded finding this path returns an empty list
    and proves nothing.
    """
    rows = (await client.get("/metrics/findings", headers=_as(oid))).json()
    assert [r["headline"] for r in rows] == [FINDING_HEADLINE]
    assert rows[0]["detail"].startswith("1 task asked")


@pytest.mark.asyncio
async def test_prompt_reader_sees_the_wording(client):
    h = _as("reader-oid")
    detail = (await client.get("/metrics/tasks/t1", headers=h)).json()
    assert detail["messages"][0]["text"] == SECRET_WORDING
    assert detail["text_hidden"] is False
    # Including the words a lever's judgement quoted, which the role is for.
    assert detail["analysis"]["lever_detail"]["goal"]["quote"] == SECRET_WORDING


@pytest.mark.asyncio
async def test_searching_wording_needs_the_role(client):
    r = await client.get("/metrics/tasks", params={"search": "redundancy"}, headers=_as("org-oid"))
    assert r.status_code == 403
    r = await client.get("/metrics/tasks", params={"search": "redundancy"}, headers=_as("reader-oid"))
    assert r.status_code == 200


@pytest.mark.asyncio
async def test_the_author_still_sees_their_own_wording(client):
    detail = (await client.get("/metrics/me/tasks/t1", headers=_as("author"))).json()
    assert SECRET_WORDING in str(detail)


# --- issue #19: a locked panel, not a fake string -------------------------
#: Every organisation endpoint that redacts wording, as the spec's acceptance
#: criteria 7-10 read them: "every organisation-gated response".
ORG_PATHS = (
    "/metrics/tasks",
    "/metrics/tasks/t1",
    "/metrics/schedules",
    "/metrics/findings",
    "/metrics/use-cases",
    "/metrics/analysis",
    "/metrics/opportunities",
    "/metrics/costs",
    "/metrics/personal/author",
    "/metrics/personal/author/analysis",
)


@pytest.mark.asyncio
@pytest.mark.parametrize("oid", ["org-oid", "reader-oid"])
async def test_no_response_body_pretends_to_be_hidden_text(client, oid):
    for path in ORG_PATHS:
        r = await client.get(path, headers=_as(oid))
        assert r.status_code == 200, path
        assert OLD_STAND_IN not in r.text, path


@pytest.mark.asyncio
@pytest.mark.parametrize("oid,hidden", [("org-oid", True), ("reader-oid", False)])
async def test_every_organisation_response_says_whether_text_is_hidden(client, oid, hidden):
    for path in ORG_PATHS:
        body = (await client.get(path, headers=_as(oid))).json()
        rows = body if isinstance(body, list) else [body]
        # An empty list has no row to carry the flag, which is the one honest
        # absence: there is nothing on the page to lock.
        for row in rows:
            assert row["text_hidden"] is hidden, path


@pytest.mark.asyncio
@pytest.mark.parametrize("oid", ["org-oid", "reader-oid"])
async def test_the_counts_come_back_whether_or_not_the_words_do(client, oid):
    """How much was said is not what was said, so the counts are not redacted."""
    detail = (await client.get("/metrics/tasks/t1", headers=_as(oid))).json()["task"]
    # ``response_count`` is gone from the payload entirely, not sent as null:
    # nothing counted a reply that was never stored.
    assert "response_count" not in detail
    assert detail["prompt_count"] == 1
    # Words across every stored message, which since the cleanup is only prompts.
    expected_words = len(SECRET_WORDING.split())
    assert detail["word_count"] == expected_words
    row = (await client.get("/metrics/tasks", headers=_as(oid))).json()[0]
    assert "response_count" not in row
    assert row["prompt_count"] == 1
    assert row["word_count"] == expected_words
    recent = (await client.get("/metrics/personal/author/analysis", headers=_as(oid))).json()["recent"]
    assert recent[0]["word_count"] == expected_words


@pytest.mark.asyncio
@pytest.mark.parametrize("oid", ["org-oid", "reader-oid"])
async def test_the_rewritten_brief_never_appears_on_an_organisation_page(client, oid):
    for path in ORG_PATHS:
        r = await client.get(path, headers=_as(oid))
        assert BETTER not in r.text, path
    recent = (await client.get("/metrics/personal/author/analysis", headers=_as(oid))).json()["recent"]
    assert recent and all(x["better_prompt"] is None for x in recent)
    # Its author does see it.
    mine = (await client.get("/metrics/me/analysis", headers=_as("author"))).json()
    assert BETTER in str(mine)


def test_the_stand_in_string_is_gone_from_the_source() -> None:
    """Acceptance criterion 7: it survives in no Python or TypeScript source.

    The changelog and the spec are allowed to name it — that is the record of
    removing it, and neither is served to a browser.
    """
    root = Path(__file__).resolve().parents[1]
    offenders = [
        p for p in root.rglob("*")
        if p.suffix in {".py", ".ts", ".tsx"}
        and "node_modules" not in p.parts
        and "alembic" not in p.parts
        # Git-ignored scratch: a throwaway probe that searches responses for the
        # string is checking for it, not shipping it.
        and ".local" not in p.parts
        and p != Path(__file__).resolve()
        and OLD_STAND_IN in p.read_text(encoding="utf-8", errors="ignore")
    ]
    assert offenders == []
