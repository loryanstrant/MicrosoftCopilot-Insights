"""Explicit fictional frustration examples; no model or tenant is contacted."""
from datetime import date, datetime, time, timedelta, timezone

from shared.copilot_apps import app_class
from shared.models import ConversationAnalysis, PromptFrustration

PREFIX = "demo-friction-"
OWNERS = ("user-00", "user-01", "user-02", "user-03", "user-04")
INSTRUCTION = "Write a short summary. Do not use a table."
COMPLAINT = "Stop ignoring me, Copilot. I said no table."
CORRECTION = "I said no table. Use a list instead, please."
#: The part of each prompt the evidence quotes, exactly as it appears in it.
ASKED_FOR = "Do not use a table."
ASKED_AGAIN = "I said no table."


def demo_messages(today: date) -> list[dict]:
    """Two prompts per conversation, and no reply.

    There is no Copilot answer in the seed because the product does not store
    one (``docs/specs/prompts-only-retention.md``). The demo therefore shows
    exactly what the classifier really sees: somebody asked for something, then
    asked for it again. It does not show, and must not be read as showing, that
    Copilot got it wrong.
    """
    start = datetime.combine(today - timedelta(days=1), time(2), timezone.utc)
    rows = []
    for i, owner in enumerate(OWNERS):
        for j, text in enumerate((INSTRUCTION, CORRECTION if i == 4 else COMPLAINT)):
            rows.append(dict(conversation_id=f"{PREFIX}{i}", message_id=str(j + 1), user_id=owner,
                             kind="prompt", text=text, text_length=len(text), word_count=len(text.split()),
                             created_at=start + timedelta(minutes=i, seconds=j),
                             app_class=app_class("Word"), conversation_type="appchat", locale="en-au",
                             prompt_origin="typed"))
    return rows


async def seed_assessments(session) -> int:
    from worker.frustration import build_targets, to_row, validate
    ids = [f"{PREFIX}{i}" for i in range(len(OWNERS))]
    # Reserved demo analyses prevent these synthetic exchanges being billed.
    for cid in ids:
        if await session.get(ConversationAnalysis, cid) is None:
            from worker.analysis import Candidate, to_row as brief_row
            checks = {"applies": True, "reason": "A clear output instruction.",
                      "quote": INSTRUCTION, "present": True, "specific": True, "actionable": True, "tip": ""}
            result = {"goal": checks, "expectation": checks, "task_type": "summarise",
                      "business_function": "operations", "complexity": "low",
                      "summary": "A summary requested without a table."}
            session.add(ConversationAnalysis(**brief_row(cid, Candidate(cid, True, None, "typed", mode="chat"),
                                                        result, model="demo", digest="demo", mode="chat", brief=INSTRUCTION)))
    count = 0
    for target in await build_targets(session, ids):
        # The second prompt is the one that asks again; the first has nothing
        # before it, so its corrective answer is "not assessable" and not "no".
        positive = target.message_id == "2"
        loud = positive and target.text == COMPLAINT
        result = {
            "frustration": {"label": "present" if loud else "absent", "quote": target.text if loud else "", "reason": ""},
            "correction": {"label": "present" if positive else "not_assessable",
                "earlier_prompt": {"turn": 1, "quote": ASKED_FOR if positive else ""},
                "target": {"quote": ASKED_AGAIN if positive else ""}, "reason": ""},
        }
        session.add(PromptFrustration(**to_row(target, validate(target, result), model="demo", digest="demo")))
        count += 1
    await session.commit()
    return count
