"""Populated frustration report check against an explicitly disposable database."""
from __future__ import annotations

import asyncio
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
if not os.environ.get('DATABASE_URL', '').startswith('postgresql') or not os.environ['DATABASE_URL'].endswith('/frustration_check'):
    raise SystemExit('Use only the disposable frustration_check PostgreSQL database.')
os.environ.update(APP_ENV='test', RUN_MIGRATIONS_ON_STARTUP='false', ADMIN_USERNAME='', ADMIN_PASSWORD='',
                  SECRET_KEY='fictional-postgres-check-signing-key')

import httpx
from sqlalchemy import select
from api.main import app
from api.frustration import report
from api.metrics import TaskFilter
from shared.db import SessionLocal, engine
from shared.models import Message, PromptFrustration
from shared.upsert import bulk_upsert
from tests.test_frustration_reports import seed, assess_fictional_exchanges, headers, PRIVATE, NOW


async def main():
    async with SessionLocal() as s:
        await seed(s)
    await assess_fictional_exchanges()
    async with SessionLocal() as s:
        data = await report(s, TaskFilter(cowork_only=False), limit=1)
        assert data['summary']['checked'] == 10, data
        assert data['summary']['frustration'] == data['summary']['correction'] == 5
        assert data['summary']['percentage'] == 50
        assert len(data['rows']) == 1 and data['total_rows'] == 10
        narrowed = await report(s, TaskFilter(cowork_only=False, apps=['Word'], users=['fiction-0']))
        assert narrowed['summary']['eligible'] == narrowed['summary']['checked'] == 2
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://fictional-qa') as c:
        for scope in ('org', 'reader'):
            out = await c.get('/metrics/frustration', headers=headers(scope))
            assert out.status_code == 200 and PRIVATE not in out.text
        for scope in ('user', 'exec', 'none'):
            assert (await c.get('/metrics/frustration', headers=headers(scope))).status_code == 403
        out = await c.get('/metrics/exec/frustration?user=fiction-0&department=Nowhere&app=Excel', headers=headers('exec'))
        assert out.status_code == 200 and out.json()['summary']['percentage'] == 50
        assert PRIVATE not in out.text and 'Fictional colleague' not in out.text
        out = await c.get('/metrics/tasks/friction-0', headers=headers('org'))
        assert PRIVATE not in out.text
        assert out.json()['messages'][-1]['friction']['frustration'] == 'present'
        out = await c.get('/metrics/tasks/friction-0', headers=headers('reader'))
        assert out.json()['messages'][-1]['friction']['evidence']['frustration']['quote'] == PRIVATE
    async with SessionLocal() as s:
        before = await s.scalar(select(Message.ingested_at).where(Message.conversation_id == 'friction-0', Message.message_id == 'a'))
        await bulk_upsert(s, Message, [dict(conversation_id='friction-0', message_id='a', user_id='fiction-0', kind='prompt', text='Write a summary. Do not use a table.')],
                          index_elements=['conversation_id','message_id'], update_keys=['text'])
        await s.commit()
        after = await s.scalar(select(Message.ingested_at).where(Message.conversation_id == 'friction-0', Message.message_id == 'a'))
        assert before == after
        await bulk_upsert(s, Message, [dict(conversation_id='friction-0', message_id='a', user_id='fiction-0', kind='prompt', text='Use a table.')],
                          index_elements=['conversation_id','message_id'], update_keys=['text'])
        await s.commit()
        data = await report(s, TaskFilter(cowork_only=False))
        assert data['summary']['pending'] == 2, data
        assert data['summary']['checked'] == 8
        assert (await s.get(PromptFrustration, ('friction-0','c'))).frustration == 'present'
    from shared.db import Base
    from tests import test_frustration_reports as clarity
    for check in (
        clarity.test_people_are_distinct_and_percentages_round_half_up,
        clarity.test_admin_status_has_no_sentiment_or_wording_and_is_admin_only,
        clarity.test_admin_gap_reasons_are_fixed_and_dimensions_independent,
        clarity.test_admin_missing_language_failed_and_stale_are_not_conflated,
        clarity.test_processed_includes_completed_missing_wording_refusals,
    ):
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.drop_all)
            await connection.run_sync(Base.metadata.create_all)
        async with SessionLocal() as session:
            await check(session)
    await engine.dispose()
    print('PostgreSQL: counts, distinct people, fixed gaps, five-role privacy, completed refusals and changed-context invalidation passed.')

if __name__ == '__main__':
    asyncio.run(main())
