"""Coverage, arithmetic and five-role boundaries for prompt friction reports."""
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import select

from api.auth import create_access_token
from api.main import app
from shared.db import SessionLocal
from shared.models import AppConfig, AppUser, Conversation, ConversationInsight, EntraUser, Message

NOW = datetime(2026, 12, 4, 1, tzinfo=timezone.utc)
PRIVATE = "Stop ignoring me, Copilot. I said no table."


async def seed(session, *, people=5):
    session.add(AppConfig(id=1, min_group_size=3))
    for i in range(people):
        uid = f"fiction-{i}"
        cid = f"friction-{i}"
        session.add(EntraUser(user_id=uid, display_name=f"Fictional colleague {i}", department="Operations"))
        session.add(Conversation(conversation_id=cid, user_id=uid, started_at=NOW,
                                 conversation_date=NOW.date(), first_prompt_id="a", app_name="Word", prompt_count=2))
        # Two prompts and nothing between them: what Copilot replied is not
        # stored (``docs/specs/prompts-only-retention.md``), and the corrective
        # finding below rests on the person's own earlier request alone.
        for n, text in [("a", "Write a summary. Do not use a table."), ("c", PRIVATE)]:
            session.add(Message(conversation_id=cid, message_id=n, user_id=uid, kind="prompt",
                                created_at=NOW + timedelta(seconds=ord(n)),
                                text=text, text_length=len(text), app_class="IPM.SkypeTeams.Message.Copilot.Word",
                                locale="en-au", prompt_origin="typed"))
        for scope in ("org", "reader", "exec", "user", "none"):
            session.add(AppUser(username=f"{scope}-{i}", role="admin" if scope == "none" else "viewer",
                                view_scope=scope, persona_user_id=uid, password_hash="never-used"))
    await session.commit()


def headers(scope, i=0):
    return {"Authorization": "Bearer " + create_access_token(f"{scope}-{i}", "viewer")}


async def test_pending_and_missing_are_not_zero_percent(session):
    from api.frustration import report
    from api.metrics import TaskFilter
    await seed(session, people=1)
    r = await report(session, TaskFilter(cowork_only=False))
    assert r["summary"]["eligible"] == 2
    assert r["summary"]["pending"] == 2
    assert r["summary"]["percentage"] is None
    m = await session.get(Message, ("friction-0", "c"))
    m.text = None
    await session.commit()
    r = await report(session, TaskFilter(cowork_only=False))
    assert r["summary"]["pending"] == 1
    assert r["summary"]["not_assessable"] == 1
    assert r["summary"]["percentage"] is None


async def test_safe_labels_personal_scope_and_roles(session):
    await seed(session)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get("/metrics/frustration")).status_code == 401
        for scope in ("user", "exec", "none"):
            assert (await client.get("/metrics/frustration", headers=headers(scope))).status_code == 403
        for scope in ("org", "reader"):
            response = await client.get("/metrics/frustration", headers=headers(scope))
            assert response.status_code == 200
            assert PRIVATE not in response.text
            assert response.json()["summary"]["eligible"] == 10
        mine = await client.get("/metrics/me/frustration?user=fiction-4", headers=headers("user"))
        assert mine.status_code == 200
        assert mine.json()["summary"]["eligible"] == 2
        assert mine.json()["rows"] == []
        assert all("user_name" not in r for r in mine.json()["rows"])
        assert (await client.get("/metrics/me/tasks/friction-4", headers=headers("user"))).status_code == 404
        assert (await client.get("/metrics/me/frustration", headers=headers("none"))).status_code == 404
        for scope in ("org", "reader", "exec"):
            agg = await client.get("/metrics/exec/frustration?user=fiction-4", headers=headers(scope))
            assert agg.status_code == 200
            assert agg.json()["withheld"] is True
            assert agg.json()["summary"] is None
            assert "Fictional colleague" not in agg.text


async def test_prompt_dates_pagination_exclusions_and_revocation(session):
    await seed(session)
    # A message date must win over the conversation opening date.
    m = await session.get(Message, ("friction-0", "c"))
    m.created_at = NOW + timedelta(days=1)
    session.add(ConversationInsight(conversation_id="friction-1", kind="typed", excluded=True))
    await session.commit()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        r = (await client.get("/metrics/frustration?limit=1", headers=headers("org"))).json()
        assert len(r["rows"]) == 1 and r["total_rows"] == 8
        assert r["summary"]["eligible"] == 8
        r = (await client.get("/metrics/frustration?date_from=2026-12-05&date_to=2026-12-05", headers=headers("org"))).json()
        assert r["summary"]["eligible"] == 1
        assert r["rows"][0]["message_id"] == "c"
        account = await session.scalar(select(AppUser).where(AppUser.username == "org-0"))
        account.view_scope = "none"
        await session.commit()
        assert (await client.get("/metrics/frustration", headers=headers("org"))).status_code == 403


async def assess_fictional_exchanges():
    import json
    from worker.frustration import run_frustration
    class Fake:
        async def complete_json(self, **kwargs):
            payload = json.loads(kwargs['user'])
            positive = payload['prompt_to_assess'] == PRIVATE
            return {
                'frustration': {'label': 'present' if positive else 'absent', 'quote': PRIVATE if positive else '', 'reason': ''},
                'correction': {'label': 'present' if positive else 'not_assessable',
                    'earlier_prompt': {'turn': 1, 'quote': 'Do not use a table.' if positive else ''},
                    'target': {'quote': PRIVATE if positive else ''}, 'reason': ''},
            }
    return await run_frustration(SessionLocal, provider=Fake(), model='fake', max_tasks=100)


async def test_checked_counts_quotes_and_disclosure_floor(session):
    from api.frustration import report
    from api.metrics import TaskFilter
    await seed(session)
    await assess_fictional_exchanges()
    r = await report(session, TaskFilter(cowork_only=False), limit=1)
    assert len(r['rows']) == 1
    assert r['summary']['checked'] == 10
    assert r['summary']['frustration'] == r['summary']['correction'] == 5
    assert r['summary']['frustration_assessable'] == 10
    assert r['summary']['percentage'] == 50
    assert r['summary']['pending'] == 0
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        org = await client.get('/metrics/tasks/friction-0', headers=headers('org'))
        assert org.status_code == 200
        assert PRIVATE not in org.text
        assert org.json()['messages'][-1]['friction']['frustration'] == 'present'
        reader = await client.get('/metrics/tasks/friction-0', headers=headers('reader'))
        assert reader.json()['messages'][-1]['friction']['evidence']['frustration']['quote'] == PRIVATE
        agg = await client.get('/metrics/exec/frustration?user=fiction-0&department=NoSuchDepartment', headers=headers('exec'))
        assert agg.status_code == 200
        assert agg.json()['summary']['percentage'] == 50
        assert 'Fictional colleague' not in agg.text and PRIVATE not in agg.text
        # A large directory does not justify a tiny assessed population.
        agg = await client.get('/metrics/exec/frustration?date_from=2030-01-01', headers=headers('exec'))
        assert agg.json()['withheld'] is True and agg.json()['summary'] is None


async def test_changed_earlier_content_is_pending_until_reassessed(session):
    from api.frustration import report
    from api.metrics import TaskFilter
    from shared.models import PromptFrustration
    from shared.upsert import bulk_upsert
    await seed(session, people=1)
    await assess_fictional_exchanges()
    await bulk_upsert(session, Message, [dict(conversation_id='friction-0', message_id='a', user_id='fiction-0',
                      kind='prompt', text='Use a table.', created_at=NOW)],
                      index_elements=['conversation_id', 'message_id'], update_keys=['text', 'created_at'])
    await session.commit()
    r = await report(session, TaskFilter(cowork_only=False))
    assert r['summary']['pending'] == 2
    assert r['summary']['frustration'] == 0
    assert r['summary']['percentage'] is None
    # The old good assessment is retained, but no longer published as current.
    assert (await session.get(PromptFrustration, ('friction-0', 'c'))).frustration == 'present'


async def test_language_gate_is_not_assessable_not_pending(session):
    from api.frustration import report
    from api.metrics import TaskFilter
    await seed(session, people=1)
    m = await session.get(Message, ('friction-0', 'c'))
    m.locale = 'ja-jp'
    await session.commit()
    await assess_fictional_exchanges()
    r = await report(session, TaskFilter(cowork_only=False))
    states = {row['message_id']: row for row in r['rows']}
    assert states['c']['frustration'] == states['c']['correction'] == 'not_assessable'
    assert r['summary']['pending'] == 0
    assert r['summary']['percentage'] == 0
    assert r['summary']['frustration_assessable'] == 1


async def test_people_are_distinct_and_percentages_round_half_up(session):
    from api.frustration import percentage, report
    from api.metrics import TaskFilter
    await seed(session, people=3)
    await assess_fictional_exchanges()
    # One owner can have several positive prompts and is still one person.
    from shared.models import PromptFrustration
    first = await session.get(PromptFrustration, ('friction-0', 'a'))
    first.frustration = 'present'
    for i in (1, 2):
        last = await session.get(PromptFrustration, (f'friction-{i}', 'c'))
        last.frustration = 'absent'
    await session.commit()
    result = (await report(session, TaskFilter(cowork_only=False)))['summary']
    assert result['frustration'] == 2
    assert result['frustration_assessable'] == 6
    assert result['people_with_frustration'] == 1
    assert result['people_assessable'] == 3
    assert result['people_percentage'] == result['percentage'] == 33.3
    assert percentage(1, 16) == 6.3
    assert percentage(0, 16) == 0
    assert percentage(0, 0) is None


async def test_admin_status_has_no_sentiment_or_wording_and_is_admin_only(session):
    await seed(session)
    await assess_fictional_exchanges()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        assert (await client.get('/admin/frustration-status')).status_code == 401
        for scope in ('user', 'org', 'reader', 'exec'):
            assert (await client.get('/admin/frustration-status', headers=headers(scope))).status_code == 403
        response = await client.get('/admin/frustration-status', headers=headers('none'))
        assert response.status_code == 200
        status = response.json()
        assert set(status) == {'eligible', 'processed', 'waiting', 'missing_wording', 'failed',
                               'frustration_not_assessable', 'correction_not_assessable', 'gaps'}
        assert status['eligible'] == status['processed'] == 10
        assert status['waiting'] == status['missing_wording'] == status['failed'] == 0
        assert status['frustration_not_assessable'] == 0
        assert status['correction_not_assessable'] == 5
        assert len(status['gaps']) == 7
        assert sum(r['correction'] for r in status['gaps']) == 5
        assert 'Fictional colleague' not in response.text and PRIVATE not in response.text
        agg = (await client.get('/metrics/exec/frustration', headers=headers('exec'))).json()['summary']
        assert agg['people_with_frustration'] == agg['people_assessable'] == 5
        assert agg['people_percentage'] == 100
        assert not {'pending', 'checked', 'eligible', 'not_assessable'} & set(agg)


async def test_admin_gap_reasons_are_fixed_and_dimensions_independent(session):
    from api.frustration import GAP_LABELS, operational_status
    from shared.models import PromptFrustration
    await seed(session, people=3)
    await assess_fictional_exchanges()
    # Arbitrary legacy/model strings never become administrator-facing text.
    a = await session.get(PromptFrustration, ('friction-0', 'c'))
    a.frustration = 'not_assessable'
    a.evidence = {'quote': PRIVATE, 'unassessable': {'frustration': PRIVATE}}
    b = await session.get(PromptFrustration, ('friction-1', 'a'))
    b.evidence = {'unassessable': {'correction': 'no_earlier_request'}}
    session.add(ConversationInsight(conversation_id='friction-2', excluded=True))
    await session.commit()
    status = await operational_status(session)
    assert status['eligible'] == status['processed'] == 4
    assert status['frustration_not_assessable'] == 1
    assert status['correction_not_assessable'] == 2
    gaps = {r['reason']: r for r in status['gaps']}
    assert gaps['no_answer']['frustration'] == 1
    assert gaps['no_earlier_request']['correction'] == 1
    assert {r['label'] for r in status['gaps']} == set(GAP_LABELS.values())
    assert PRIVATE not in str(status)


async def test_admin_missing_language_failed_and_stale_are_not_conflated(session):
    from api.frustration import operational_status
    from shared.models import PromptFrustration
    await seed(session, people=3)
    missing = await session.get(Message, ('friction-0', 'a'))
    missing.text = None
    japanese = await session.get(Message, ('friction-1', 'a'))
    japanese.locale = 'ja-jp'
    await session.commit()
    await assess_fictional_exchanges()
    # Failure rows deliberately lack a freshness stamp, as the worker writes them.
    failed = await session.get(PromptFrustration, ('friction-2', 'a'))
    failed.status = 'failed'
    failed.context_updated_at = None
    failed.context_message_count = None
    stale = await session.get(Message, ('friction-2', 'c'))
    stale.text = 'Changed prompt'
    await session.commit()
    status = await operational_status(session)
    assert status['eligible'] == 6
    assert status['processed'] == 3  # two English findings plus the completed no-wording refusal
    assert status['waiting'] == 2  # failed + stale
    assert status['failed'] == 1
    assert status['missing_wording'] == 1
    gaps = {r['reason']: r for r in status['gaps']}
    assert gaps['no_wording']['frustration'] == 1
    assert gaps['language_not_validated']['frustration'] == 1


async def test_processed_includes_completed_missing_wording_refusals(session):
    from api.frustration import operational_status
    await seed(session, people=1)
    missing = await session.get(Message, ('friction-0', 'c'))
    missing.text = None
    await session.commit()
    before = await operational_status(session)
    assert before['processed'] == 0
    assert before['waiting'] == before['missing_wording'] == 1
    await assess_fictional_exchanges()
    after = await operational_status(session)
    assert after['processed'] == after['eligible'] == 2
    assert after['waiting'] == 0
    assert after['missing_wording'] == 1
