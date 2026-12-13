"""SQLAlchemy 2.0 ORM models.

Uses the project's Conversation/Message vocabulary: a Graph interaction-history
*session* in any Copilot app is a **Conversation**, and each interaction inside
it is a **Message** — always a prompt, because what Copilot replied is not
stored (``docs/specs/prompts-only-retention.md``). Postgres-specific column types
(JSONB, ARRAY) fall back to portable JSON variants under SQLite so the
test-suite can run without a Postgres instance.
"""
from __future__ import annotations

from datetime import date, datetime, timezone

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    case,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from shared.db import Base
from shared.copilot_apps import report_app_sql
# Register the table before create_all, even when API routes load later.
from shared.outcome_models import TargetRevision as TargetRevision
from shared.researcher import conversation_app_label

# Portable column types: JSONB/ARRAY on Postgres, plain JSON on SQLite (tests).
JsonType = JSONB().with_variant(JSON(), "sqlite")
StrArray = ARRAY(String).with_variant(JSON(), "sqlite")


class Conversation(Base):
    """One Copilot conversation, in any Copilot app.

    A conversation is a Graph interaction-history *session* (``sessionId``) —
    the same value the audit log calls ``ThreadId``. Every Copilot app is
    collected (phase 3, issue #18); a conversation in the Cowork app class is a
    **Cowork task** and carries the extra Cowork fields below, which stay empty
    for every other app.

    The row is a rollup over its :class:`Message` rows and is rebuilt from them
    after every collection (see :mod:`worker.conversations`), so it never holds
    anything that could not be recomputed.
    """

    __tablename__ = "conversations"

    conversation_id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = mapped_column(Text, index=True)
    # Which Copilot app this conversation happened in. ``app_class`` is Graph's
    # own value, kept raw so an app Microsoft adds is stored rather than
    # dropped; ``app_name`` is the product's name for it (shared.copilot_apps).
    app_class: Mapped[str | None] = mapped_column(Text, index=True)
    app_name: Mapped[str | None] = mapped_column(Text, index=True)
    # Graph's ``conversationType``: bizchat | webchat | coworkchat | taskchat |
    # appchat, as measured. Related to the app class but not the same thing.
    conversation_type: Mapped[str | None] = mapped_column(Text, index=True)
    # A Cowork task. Indexed because the Cowork-only pages and the schedule and
    # wastage analysis all filter on it.
    is_cowork: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", index=True
    )
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), index=True
    )
    last_activity_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # UTC date of started_at; the date slicers and daily charts group on it.
    conversation_date: Mapped[date | None] = mapped_column(Date, index=True)
    prompt_count: Mapped[int] = mapped_column(Integer, default=0)
    # Both counted Copilot's replies, which are not stored
    # (``docs/specs/prompts-only-retention.md``). Nullable, and written NULL on
    # every rebuild, because "it never replied" and "replies were never kept"
    # are different claims and only the second one is true. Never 0.
    response_count: Mapped[int | None] = mapped_column(Integer)
    empty_response_count: Mapped[int | None] = mapped_column(Integer)
    first_prompt_id: Mapped[str | None] = mapped_column(Text)
    # Also NULL, and for the same reason: this was the first message to the last
    # one, and most of the messages in a Cowork task were its own progress
    # replies. The span between a person's prompts is a real measurement but it
    # is not how long the work took, so writing it here would answer a question
    # nothing can answer any more.
    elapsed_seconds: Mapped[int | None] = mapped_column(Integer)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


# The Cowork clause. Collection widened in phase 3 (issue #18), analysis in
# phase 7a (issue #22), and the pages that can honestly show every app widened
# in 7b — Conversations, Use cases, Opportunities and Patterns. What still
# carries this clause is what is *about Cowork*: schedules, wastage, tools and
# models, the credit share, and the outcome of a handed-over task
# (``docs/parity.md`` → *Keep Cowork-only*). Grep for it to find every one of
# them.
#
# A SQLAlchemy expression is immutable, so one shared object is safe to reuse
# in as many queries as want it.
COWORK_ONLY = Conversation.is_cowork.is_(True)

#: What to call a conversation whose app Graph did not stamp. Cowork
#: conversations collected before phase 3 have no ``app_name``, so they are
#: named from the flag that does know rather than being lumped in as unknown.
UNKNOWN_APP = "Unknown"

#: The app a conversation belongs to, as a label that is never null — the other
#: side of ``COWORK_ONLY`` and kept beside it for that reason. It lives here
#: rather than in :mod:`api.usage`, where it started, because both filters need
#: it now and :mod:`api.usage` imports from :mod:`api.metrics`: defining it
#: there and importing it back would be a cycle.
# APP_LABEL is built after all models are registered, at the end of this file.


class Message(Base):
    """One prompt inside a conversation.

    A prompt and never a reply: what Copilot sent back is not stored
    (``docs/specs/prompts-only-retention.md``). The ``CHECK`` below is the
    backstop under the three enforcement points in code — it also covers raw
    SQL and the demo seeder, which build these rows directly rather than through
    :func:`worker.ingest.store_messages`.

    Keyed on (conversation_id, message_id) rather than the Graph id alone: the id is a
    millisecond timestamp, so two people's messages can share one. The audit
    log's ``Messages[].Id`` is the same value, which is how later enrichment
    joins back to these rows.
    """

    __tablename__ = "messages"
    __table_args__ = (
        CheckConstraint("kind = 'prompt'", name="ck_messages_prompt_only"),
    )

    conversation_id: Mapped[str] = mapped_column(Text, primary_key=True)
    message_id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = mapped_column(Text, index=True)
    tenant_id: Mapped[str | None] = mapped_column(Text)
    # Always "prompt" (the person, or a schedule acting as them). Kept as a
    # column rather than dropped: every reader filters on it, and it is what the
    # constraint above and the cleanup both work against while a database still
    # holds reply rows that have not been removed yet.
    kind: Mapped[str] = mapped_column(Text, index=True)
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), index=True
    )
    text: Mapped[str | None] = mapped_column(Text)
    text_length: Mapped[int] = mapped_column(Integer, default=0)
    # Whitespace-split word count (worker.transforms), computed alongside
    # text_length at ingest. A character count is not a word count.
    word_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # The replying agent's id, which only a reply ever carried. Always NULL now,
    # and written NULL by the transform so re-collecting a conversation clears
    # whatever a reply-era row held.
    from_app_id: Mapped[str | None] = mapped_column(Text)
    attachment_count: Mapped[int] = mapped_column(Integer, default=0)
    locale: Mapped[str | None] = mapped_column(Text)
    # What Graph stamped on this interaction. The conversation's own app is the
    # rollup of its messages' values (worker.conversations); these are kept per message
    # so the rollup can always be recomputed from the rows it came from.
    app_class: Mapped[str | None] = mapped_column(Text, index=True)
    conversation_type: Mapped[str | None] = mapped_column(Text)
    # Prompts only: "typed" (a person wrote it) | "system" (something raised it
    # on their behalf). Both are collected; only typed ones are analysed
    # (docs/consolidation.md). See worker.transforms for how it is decided and
    # what is still unproven about it.
    prompt_origin: Mapped[str | None] = mapped_column(Text, index=True)
    # The prompt's own envelope, in the one form this product persists
    # (``shared.prompt_only.retained_envelope``) — the same payload the usage
    # source record holds, so the two can never disagree about one interaction.
    raw_json: Mapped[dict | None] = mapped_column(JsonType)
    # When this row last took on new content, and the one thing that says so.
    #
    # Load-bearing beyond observability: it is half of the context watermark
    # that decides whether a per-prompt finding is still about the exchange as
    # it stands (``worker.frustration.current_condition``). A finding made
    # against an earlier version of a conversation has to stop reading as
    # current, and this column is what makes that detectable.
    #
    # ``onupdate`` is a **Python** clock and not ``func.now()`` on purpose. In
    # PostgreSQL ``now()`` is the transaction's start time, so two statements in
    # one transaction stamp the same instant; in SQLite ``CURRENT_TIMESTAMP``
    # has one-second resolution. Either way a change made in the same
    # transaction, or in the same second, as the previous one could land with an
    # unmoved stamp — which would publish a stale finding as a current one.
    #
    # ``onupdate`` covers ORM updates. The collector's own path is an INSERT ...
    # ON CONFLICT, which no ``onupdate`` reaches, so ``shared.upsert`` moves the
    # stamp there itself — and only when content actually differs, so a
    # re-collection of unchanged messages still invalidates nothing.
    ingested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class AuditRecord(Base):
    """One Purview ``CopilotInteraction`` audit record, from any Copilot app.

    The audit log carries no prompt text, but it is the only source of the
    tools, model, files and approvals behind a conversation, and of which agent
    answered it. ``ThreadId`` in the record is the conversation's id, and
    ``Messages[].Id`` matches :class:`Message` ids. The
    event payload is kept so every derived table below can be rebuilt without
    asking Purview again — its queries take minutes and are throttled.
    """

    __tablename__ = "audit_records"

    record_id: Mapped[str] = mapped_column(Text, primary_key=True)
    conversation_id: Mapped[str | None] = mapped_column(Text, index=True)
    user_id: Mapped[str | None] = mapped_column(Text, index=True)
    user_principal_name: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), index=True
    )
    app_identity: Mapped[str | None] = mapped_column(Text)
    agent_name: Mapped[str | None] = mapped_column(Text, index=True)
    # The rest of the agent fields (issue #8): kept from version 1 so agent
    # history exists when the version 2 Agents page arrives.
    agent_id: Mapped[str | None] = mapped_column(Text)
    agent_version: Mapped[str | None] = mapped_column(Text)
    app_host: Mapped[str | None] = mapped_column(Text)
    # Original envelope is retained for strict type, workload and tenant proof.
    # NULL on legacy rows; missing evidence must not be inferred during rebuild.
    tenant_id: Mapped[str | None] = mapped_column(Text)
    # Both payloads are minimised on the way in by
    # ``shared.prompt_only.strip_audit_text``: the named text-bearing fields
    # come out, and so does any unexpectedly long string outside the metadata
    # allowlist, so a tenant whose audit records carry wording this product has
    # not seen does not get it stored. The field names and counts are reported;
    # the values are not (``docs/specs/prompts-only-retention.md``).
    raw_payload: Mapped[dict | None] = mapped_column(JsonType)
    # CopilotEventData with the @odata.type noise removed.
    event: Mapped[dict | None] = mapped_column(JsonType)
    ingested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class ConversationAudit(Base):
    """Per-conversation summary of what the audit log says it used.

    Rebuilt wholesale from :class:`AuditRecord` rows, like :class:`Conversation` is
    from its messages. A conversation with no row here has not been matched to
    the audit log yet (Purview lags the interaction export by up to a day).

    Ungated, like the rest of enrichment: :mod:`worker.audit` searches for every
    ``CopilotInteraction`` record with no app filter, so a Word or Outlook
    conversation gets a row here too.
    """

    __tablename__ = "conversation_audit"

    conversation_id: Mapped[str] = mapped_column(Text, primary_key=True)
    records: Mapped[int] = mapped_column(Integer, default=0)
    # Normalised model keys (e.g. "gpt-6.1-sol"), most-used first.
    models: Mapped[list | None] = mapped_column(JsonType)
    primary_model: Mapped[str | None] = mapped_column(Text, index=True)
    tool_calls: Mapped[int] = mapped_column(Integer, default=0)
    distinct_tools: Mapped[int] = mapped_column(Integer, default=0)
    files_created: Mapped[int] = mapped_column(Integer, default=0)
    files_read: Mapped[int] = mapped_column(Integer, default=0)
    approvals_requested: Mapped[int] = mapped_column(Integer, default=0)
    approvals_reused: Mapped[int] = mapped_column(Integer, default=0)
    used_skills: Mapped[bool] = mapped_column(Boolean, default=False)
    used_subagents: Mapped[bool] = mapped_column(Boolean, default=False)
    set_up_schedule: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class ConversationTool(Base):
    """A tool a conversation used, with the raw name normalised into a group and label."""

    __tablename__ = "conversation_tools"

    conversation_id: Mapped[str] = mapped_column(Text, primary_key=True)
    tool_key: Mapped[str] = mapped_column(Text, primary_key=True)
    raw_name: Mapped[str] = mapped_column(Text)
    tool_group: Mapped[str] = mapped_column(Text, index=True)
    label: Mapped[str] = mapped_column(Text)
    # Set for custom MCP plugins (``mcp__<guid>__action``), whose names Graph
    # does not resolve without Agent 365 licensing.
    plugin_id: Mapped[str | None] = mapped_column(Text)
    # Internal plumbing (task lists, tool search) — counted, never charted.
    hidden: Mapped[bool] = mapped_column(Boolean, default=False)
    # Audit records in this conversation that listed the tool.
    uses: Mapped[int] = mapped_column(Integer, default=0)


class ConversationFile(Base):
    """A file a conversation created or read, as named in the audit log."""

    __tablename__ = "conversation_files"

    conversation_id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, primary_key=True)
    # "created" (Cowork's output/ folder) | "provided" (input/) | "read".
    direction: Mapped[str] = mapped_column(Text)
    file_type: Mapped[str | None] = mapped_column(Text)


class ConversationApproval(Base):
    """An action that needed the person's approval, and how it was settled."""

    __tablename__ = "conversation_approvals"

    conversation_id: Mapped[str] = mapped_column(Text, primary_key=True)
    action: Mapped[str] = mapped_column(Text, primary_key=True)
    requested: Mapped[int] = mapped_column(Integer, default=0)
    granted_once: Mapped[int] = mapped_column(Integer, default=0)
    granted_always: Mapped[int] = mapped_column(Integer, default=0)
    # Allowed without asking because an earlier "always" covered it — the
    # usual shape of a scheduled run.
    reused_grant: Mapped[int] = mapped_column(Integer, default=0)
    preempted: Mapped[int] = mapped_column(Integer, default=0)
    denied: Mapped[int] = mapped_column(Integer, default=0)


class ConversationInsight(Base):
    """What the deterministic analysis concluded about one task.

    Rebuilt for every task after each collection (see :mod:`worker.derive`),
    so labels are retroactive: a schedule's first run becomes "scheduled" once
    its second run is seen.
    """

    __tablename__ = "conversation_insights"

    conversation_id: Mapped[str] = mapped_column(Text, primary_key=True)
    # typed | scheduled | repeated | schedule_setup | likely_scheduled
    kind: Mapped[str] = mapped_column(Text, index=True, default="typed")
    schedule_id: Mapped[str | None] = mapped_column(Text, index=True)
    fingerprint: Mapped[str | None] = mapped_column(Text, index=True)
    # Working and waiting time came from the gaps between messages, and most of
    # those messages were Copilot's own progress replies. With replies not
    # stored these are NULL — not available
    # (``docs/specs/prompts-only-retention.md``). They are **not** re-derived
    # from the gaps between a person's prompts: that is a different measurement
    # and would read as this one.
    active_seconds: Mapped[int | None] = mapped_column(Integer)
    waiting_seconds: Mapped[int | None] = mapped_column(Integer)
    longest_wait_seconds: Mapped[int | None] = mapped_column(Integer)
    # Needed a measured waiting time, so also NULL. Nullable rather than false:
    # false would say the person never waited for an approval.
    waited_for_approval: Mapped[bool | None] = mapped_column(Boolean)
    # Was read from the wording of the last reply ("No emails arrived…"), so
    # NULL. Nullable rather than false, which would report that no scheduled run
    # ever found nothing — a fabricated success.
    empty_result: Mapped[bool | None] = mapped_column(Boolean)
    off_hours: Mapped[bool] = mapped_column(Boolean, default=False)
    # An approval was asked for and never answered, so the task stopped there.
    stalled_on_approval: Mapped[bool] = mapped_column(Boolean, default=False)
    excluded: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    local_started_at: Mapped[str | None] = mapped_column(Text)


class ConversationAnalysis(Base):
    """What Azure OpenAI concluded about one task.

    Written once per task and kept until the task's content changes
    (``input_hash``), so a re-run never pays twice for the same analysis. For a
    schedule, one representative run is analysed and classified but not scored:
    its brief was written by Cowork, not by the person (``scored`` is false).

    Since prompts-only retention the judge is shown the person's prompts and
    nothing Copilot replied (``docs/specs/prompts-only-retention.md``). On rows
    judged before that, the cleanup clears what the answer could have got into:
    ``outcome``, ``outcome_reason``, ``summary``, ``insight``, ``coaching_tip``
    and ``better_prompt``, with ``legacy_basis`` recording that it did. What it
    preserves is the scoring — ``delegation_score``, the lever ratings,
    ``lever_detail`` and ``framework_version`` — because those were calculated
    from the brief the person wrote, and because the owner asked for the Brief
    scores to be kept rather than silently changed.
    """

    __tablename__ = "conversation_analysis"

    conversation_id: Mapped[str] = mapped_column(Text, primary_key=True)
    # ok | failed | language_not_validated
    #
    # ``language_not_validated`` is not a failure and nothing is owed: the brief
    # was written in a language the Brief score has not been proven in, so it
    # was deliberately never sent (``shared.language``). The next run will not
    # "try again", and the page says so in those words.
    status: Mapped[str] = mapped_column(Text, default="ok", index=True)
    error: Mapped[str | None] = mapped_column(Text)
    # What the brief was taken to be written in, and how that was decided —
    # "script" (measured from the characters themselves), "locale" (the Copilot
    # client's display setting) or "nothing" (no evidence either way, which is
    # analysed). Both stored, because "Japanese, measured" and "Japanese,
    # because the client was set to Japanese" are different claims. NULL on
    # rows written before this existed, and on a scheduled run, whose brief is
    # Cowork's own words and is never scored.
    language: Mapped[str | None] = mapped_column(Text, index=True)
    language_basis: Mapped[str | None] = mapped_column(Text)
    input_hash: Mapped[str | None] = mapped_column(Text)
    model: Mapped[str | None] = mapped_column(Text)
    analysed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    # Whether the delegation levers were scored (false for scheduled runs).
    scored: Mapped[bool] = mapped_column(Boolean, default=True)
    schedule_id: Mapped[str | None] = mapped_column(Text, index=True)
    # Which version of the brief-quality framework judged this row. Scores are
    # not comparable across versions, so a row that predates version 1 has no
    # score at all rather than one on a scale nothing else uses.
    framework_version: Mapped[int | None] = mapped_column(Integer)
    # Brief quality, 1-10, calculated from the lever ratings (never asked of
    # the model). Called "Brief score" on screen; the column keeps its original
    # name, because renaming it buys nothing and costs every reader of it.
    delegation_score: Mapped[int | None] = mapped_column(Integer)
    # Each lever 0-3: 0 needed but absent, 1 vague, 2 adequate, 3 specific and
    # actionable. NULL means the lever did not apply to this task.
    goal: Mapped[int | None] = mapped_column(Integer)
    context: Mapped[int | None] = mapped_column(Integer)
    sources: Mapped[int | None] = mapped_column(Integer)
    expectation: Mapped[int | None] = mapped_column(Integer)
    deliverable: Mapped[int | None] = mapped_column(Integer)
    guardrails: Mapped[int | None] = mapped_column(Integer)
    done_criteria: Mapped[int | None] = mapped_column(Integer)
    # How many levers applied, so a page can say "8, over 5 levers" rather than
    # implying every brief was judged on the same number of things.
    levers_applied: Mapped[int | None] = mapped_column(Integer)
    # Per lever: whether it applied and why, the part of the brief that covered
    # it, the three yes/no checks and the coaching tip. This is what "why did I
    # get that?" is answered from. That quoted part is called ``quote`` and
    # never ``evidence``: ``api/redact.py`` hides wording by field name, and
    # ``evidence`` already means counts an organisation viewer is meant to see.
    # One name, one meaning.
    lever_detail: Mapped[dict | None] = mapped_column(JsonType)
    weakest_lever: Mapped[str | None] = mapped_column(Text)
    # No longer produced. The judge read how a task ended from Cowork's final
    # answer, which is not stored (``docs/specs/prompts-only-retention.md``).
    # Inferring "completed" from the audit record — a file appeared, so it must
    # have worked — would be a fabricated success, so there is no outcome at
    # all. The columns stay so the cleanup can clear what they hold; nothing
    # writes them.
    outcome: Mapped[str | None] = mapped_column(Text, index=True)
    outcome_reason: Mapped[str | None] = mapped_column(Text)
    # Set to ``response_visible`` by the cleanup on a row that was judged while
    # Copilot's reply was still there, and NULL on every row judged since.
    #
    # It is the provenance of a kept score. The lever ratings and the Brief
    # score are preserved — the owner asked for that, and they were calculated
    # from the brief the person wrote — but the free-text narrative on those
    # rows was written by a judge that could see the answer, so the cleanup
    # clears the narrative and this column records why the row is part score and
    # part blank. The alternative, re-judging every one of them, is a paid model
    # call per conversation that nobody asked for.
    legacy_basis: Mapped[str | None] = mapped_column(Text, index=True)
    task_type: Mapped[str | None] = mapped_column(Text, index=True)
    business_function: Mapped[str | None] = mapped_column(Text, index=True)
    use_case: Mapped[str | None] = mapped_column(Text, index=True)
    data_sources: Mapped[list | None] = mapped_column(JsonType)
    destinations: Mapped[list | None] = mapped_column(JsonType)
    complexity: Mapped[str | None] = mapped_column(Text)
    # One neutral sentence on what the task was for. This is the Prompt
    # Analyser's ``conversationTheme`` under the name this product already gave
    # it: both are "what was this person trying to achieve", and two columns
    # holding one meaning is how a report ends up contradicting itself.
    summary: Mapped[str | None] = mapped_column(Text)
    # How the person sounded across the conversation (shared.governance).
    # positive | neutral | negative, or NULL when the model gave nothing usable.
    sentiment: Mapped[str | None] = mapped_column(Text, index=True)
    # One or two plain sentences for an adoption report: what this task says
    # about how Copilot is being used here. Carried over from the Prompt
    # Analyser's ``conversationInsight``, and the one carry-over this product
    # had no column for — the summary says what the task was, the insight says
    # what it tells you.
    insight: Mapped[str | None] = mapped_column(Text)
    coaching_tip: Mapped[str | None] = mapped_column(Text)
    better_prompt: Mapped[str | None] = mapped_column(Text)
    # Whether any prompt in the conversation carries personal or confidential
    # data. **Derived**, never asked for: it is the sensitive-information
    # confidence on this conversation's prompts crossing
    # ``shared.governance.FLAG_THRESHOLD``. One question to the model, one
    # answer, one meaning — asking for a boolean as well would give two
    # sources for one fact and no way to tell which was right.
    sensitive_info: Mapped[bool] = mapped_column(Boolean, default=False)


class MessageAnalysis(Base):
    """What the model concluded about one prompt, for the governance flags.

    Deliberately NOT columns on :class:`Message`. That table is rebuilt from
    Graph after every collection (see :mod:`worker.ingest`), so analysis stored
    there would be thrown away by the next ingest — this is the same split, and
    for the same reason, as :class:`ConversationAnalysis` sitting beside
    :class:`Conversation` rather than inside it.

    ``prompt_index`` is the position the model was shown — 0 is the brief, 1
    onwards are the follow-ups, in order. The model answers by that index and
    never by ``message_id``: the ids are millisecond timestamps, long enough to
    mangle and meaningless to the judgement, and the mapping back is ours to
    make rather than the model's to repeat.

    Rows exist only for prompts that were actually sent to the model. A long
    conversation is clipped to a character budget
    (``worker.analysis.MAX_PROMPT_CHARS``), so its later prompts have no row —
    which is "not judged", not "nothing found".
    """

    __tablename__ = "message_analysis"

    conversation_id: Mapped[str] = mapped_column(Text, primary_key=True)
    message_id: Mapped[str] = mapped_column(Text, primary_key=True)
    prompt_index: Mapped[int] = mapped_column(Integer, default=0)
    # positive | neutral | negative (shared.governance.SENTIMENTS).
    sentiment: Mapped[str | None] = mapped_column(Text, index=True)
    # summarise | create | draft | review | analyse | ask | transcribe —
    # the Prompt Analyser's own list (shared.governance.PROMPT_CATEGORIES).
    category: Mapped[str | None] = mapped_column(Text, index=True)
    # Three governance confidences, 1-10, clamped on the way in. At or above
    # ``shared.governance.FLAG_THRESHOLD`` the prompt counts as containing one.
    # NULL means the model did not answer, which is not the same as a 1.
    name_confidence: Mapped[int | None] = mapped_column(Integer)
    sensitive_confidence: Mapped[int | None] = mapped_column(Integer)
    profanity_confidence: Mapped[int | None] = mapped_column(Integer)
    analysed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class CoachingFeedback(Base):
    """One person's answer to "Was this tip useful?" on one coached task.

    One row per person per coached task, so answering again changes the answer
    rather than adding a second one. ``user_id`` is the Entra object id — the
    same string as :attr:`Conversation.user_id` — because the control is on the
    personal pages and the route derives the person from their token, never from
    anything the browser sends.

    ``tip_hash`` is a short hash of the coaching tip the answer was about. The
    judge is re-run whenever a task's content or the judge's own prompt changes
    (see :class:`ConversationAnalysis`), and the tip it writes can come back
    worded differently; without this, an old thumbs-down would be read as a
    verdict on words that no longer exist. A row whose hash no longer matches
    the current tip is an answer to a previous tip, and whoever calibrates the
    coaching can tell the difference.

    This is for calibrating the coaching after 1.0 (``docs/build-plan.md`` →
    phase 6) and is never used for performance management: it says whether a
    tip landed, not whether a person is doing well
    (``docs/implementation/07-privacy-and-data.md``).
    """

    __tablename__ = "coaching_feedback"

    conversation_id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = mapped_column(Text, primary_key=True, index=True)
    useful: Mapped[bool] = mapped_column(Boolean, nullable=False)
    tip_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    answered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class UseCase(Base):
    """One entry in the organisation's use-case catalogue.

    Azure OpenAI names each task's use case on its own, so the same work done
    by different people arrives under slightly different labels. The catalogue
    groups those labels (see :mod:`worker.catalogue`); its id is a slug of the
    name, so a rebuild that keeps a name keeps any decision made against it.
    """

    __tablename__ = "use_cases"

    use_case_id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    task_type: Mapped[str | None] = mapped_column(Text)
    business_function: Mapped[str | None] = mapped_column(Text)
    # model | fallback (one entry per label, when Azure OpenAI isn't set up)
    source: Mapped[str] = mapped_column(Text, default="model")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class UseCaseLabel(Base):
    """Which catalogue entry a per-task use-case label belongs to."""

    __tablename__ = "use_case_labels"

    # Lower-cased, whitespace-collapsed label (see worker.catalogue.label_key).
    label_key: Mapped[str] = mapped_column(Text, primary_key=True)
    label: Mapped[str] = mapped_column(Text)
    use_case_id: Mapped[str] = mapped_column(Text, index=True)


class Opportunity(Base):
    """A use case several people do separately, and how it could be delivered once.

    The candidates are chosen deterministically; Azure OpenAI recommends the
    route. ``decision`` is the administrator's and survives re-analysis.
    """

    __tablename__ = "opportunities"

    use_case_id: Mapped[str] = mapped_column(Text, primary_key=True)
    # ok | failed
    status: Mapped[str] = mapped_column(Text, default="ok")
    error: Mapped[str | None] = mapped_column(Text)
    input_hash: Mapped[str | None] = mapped_column(Text)
    model: Mapped[str | None] = mapped_column(Text)
    analysed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    # The evidence the recommendation was made from (people, runs, sources…).
    evidence: Mapped[dict | None] = mapped_column(JsonType)
    # cowork_skill | copilot_studio_agent | foundry_agent | power_automate |
    # existing_feature | leave_as_is
    route: Mapped[str | None] = mapped_column(Text, index=True)
    route_reason: Mapped[str | None] = mapped_column(Text)
    alternative_route: Mapped[str | None] = mapped_column(Text)
    alternative_reason: Mapped[str | None] = mapped_column(Text)
    title: Mapped[str | None] = mapped_column(Text)
    proposal: Mapped[str | None] = mapped_column(Text)
    shared_part: Mapped[str | None] = mapped_column(Text)
    personal_part: Mapped[str | None] = mapped_column(Text)
    existing_feature: Mapped[str | None] = mapped_column(Text)
    benefit: Mapped[str | None] = mapped_column(Text)
    effort: Mapped[str | None] = mapped_column(Text)  # low | medium | high
    confidence: Mapped[str | None] = mapped_column(Text)  # low | medium | high
    # open | considering | planned | dismissed — set by an administrator.
    decision: Mapped[str] = mapped_column(Text, default="open", server_default="open")
    decision_note: Mapped[str | None] = mapped_column(Text)
    decided_by: Mapped[str | None] = mapped_column(Text)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# --- cost and credits ---------------------------------------------------------
class AzureDailyCost(Base):
    """One day's Azure spend for one resource group and meter category.

    From the Cost Management Query API (app-only, Cost Management Reader on the
    subscription). Cost restates as charges settle, so a trailing window is
    deleted and re-read on every collection.
    """

    __tablename__ = "azure_daily_costs"
    __table_args__ = (
        UniqueConstraint(
            "cost_date", "subscription_id", "resource_group", "meter_category",
            name="uq_azure_daily_cost",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    cost_date: Mapped[date] = mapped_column(Date, index=True)
    subscription_id: Mapped[str] = mapped_column(Text, index=True)
    resource_group: Mapped[str] = mapped_column(Text, default="")
    meter_category: Mapped[str] = mapped_column(Text, default="")
    cost: Mapped[float] = mapped_column(Float, default=0)
    currency: Mapped[str | None] = mapped_column(Text)
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CreditImport(Base):
    """One uploaded admin-centre export — kept so an administrator can see what
    is loaded, for which period, and remove it."""

    __tablename__ = "credit_imports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # credits | usage
    kind: Mapped[str] = mapped_column(Text, index=True)
    # credits: user | service | group | summary; usage: user
    scope_type: Mapped[str] = mapped_column(Text, default="user")
    period_start: Mapped[date | None] = mapped_column(Date)
    period_end: Mapped[date | None] = mapped_column(Date)
    filename: Mapped[str | None] = mapped_column(Text)
    rows: Mapped[int] = mapped_column(Integer, default=0)
    imported: Mapped[int] = mapped_column(Integer, default=0)
    skipped: Mapped[int] = mapped_column(Integer, default=0)
    # The header matched for the figure that matters, and every header seen —
    # names only, so a report of zeroes can be told apart from an unknown column.
    matched_column: Mapped[str | None] = mapped_column(Text)
    headers: Mapped[list | None] = mapped_column(JsonType)
    detail: Mapped[str | None] = mapped_column(Text)
    uploaded_by: Mapped[str | None] = mapped_column(Text)
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CreditConsumption(Base):
    """Copilot Credits from the admin-centre export, for one scope and period."""

    __tablename__ = "credit_consumption"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    import_id: Mapped[int] = mapped_column(Integer, index=True)
    period_start: Mapped[date] = mapped_column(Date, index=True)
    period_end: Mapped[date] = mapped_column(Date, index=True)
    scope_type: Mapped[str] = mapped_column(Text, index=True)
    # Lower-cased UPN for users; the service or group name otherwise.
    scope_id: Mapped[str] = mapped_column(Text, index=True)
    scope_name: Mapped[str | None] = mapped_column(Text)
    license_type: Mapped[str | None] = mapped_column(Text)
    credits: Mapped[float] = mapped_column(Float, default=0)
    prepaid_credits: Mapped[float | None] = mapped_column(Float)
    paygo_credits: Mapped[float | None] = mapped_column(Float)
    user_count: Mapped[int | None] = mapped_column(Integer)


class CoworkUsageReport(Base):
    """One person's row from the admin-centre Cowork usage report — Microsoft's
    own task counts, used to check what was collected and how schedules were
    recognised."""

    __tablename__ = "cowork_usage_reports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    import_id: Mapped[int] = mapped_column(Integer, index=True)
    period_start: Mapped[date] = mapped_column(Date, index=True)
    period_end: Mapped[date] = mapped_column(Date, index=True)
    user_principal_name: Mapped[str] = mapped_column(Text, index=True)
    display_name: Mapped[str | None] = mapped_column(Text)
    total_tasks: Mapped[int] = mapped_column(Integer, default=0)
    scheduled_tasks: Mapped[int] = mapped_column(Integer, default=0)
    user_initiated_tasks: Mapped[int] = mapped_column(Integer, default=0)
    active_days: Mapped[int] = mapped_column(Integer, default=0)
    last_activity_date: Mapped[date | None] = mapped_column(Date)


class ConversationCost(Base):
    """Estimated Copilot Credits for one task.

    The export gives credits per person per period, not per task, so a
    person's credits are shared across their tasks in that period by working
    time (see :mod:`worker.costs`). Rebuilt wholesale after every import and
    collection.
    """

    __tablename__ = "conversation_costs"

    conversation_id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = mapped_column(Text, index=True)
    credits: Mapped[float] = mapped_column(Float, default=0)
    # user_share | scaled_to_cowork
    basis: Mapped[str] = mapped_column(Text, default="user_share")
    period_start: Mapped[date] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date)


# --- Copilot Credits, read from Graph -----------------------------------------
# Eight tables rather than one, because Microsoft serves eight reports at five
# different grains and restates each of them on its own schedule
# (``docs/sources/copilot-credits.md``). Folding them into a single "credits"
# table would mean either inventing the columns one report does not have or
# re-deriving a figure that Microsoft already publishes — and *every* figure here
# comes from Microsoft rather than from our arithmetic (``AGENTS.md`` → *Measured,
# not invented*).
#
# Three decisions run through all eight:
#
# * **Every quantity is nullable.** Absent and zero are opposite claims on this
#   API: a ``404 usageDataUnavailable`` means the source reported nothing, which
#   is not "nobody spent a credit". Only a read that finished with a row writes
#   a zero.
# * **Provider strings are stored verbatim**, never mapped onto something the
#   product recognises. An unrecognised one sets ``partial`` and says why in
#   ``note``, so a service Microsoft adds tomorrow is visible as new rather than
#   silently filed under something it is not.
# * **``provider_as_of`` is Microsoft's own watermark** and is left NULL when the
#   report carries none. The time we fetched a figure is not the time the figure
#   describes — the balance ran about 2.5 hours behind the clock when measured —
#   and a freshness line built from the request time would be a true statement
#   about us and a false one about the data.
class CreditBalance(Base):
    """The tenant's credit balance, one row per billing method.

    Replaced in place on every successful read: this is a current balance and
    not a series. ``remaining_quantity`` is Microsoft's ``remainingQuantity``
    and is never computed as purchased − consumed — the two disagree, because
    purchased is not a cap and non-billable consumption does not come out of a
    paid pool (``docs/sources/copilot-credits.md`` → *Rule 6*).

    Pay-as-you-go reports ``consumedQuantity`` alone. The other three stay NULL
    for it, which is the honest shape: there is nothing purchased to run out of.
    """

    __tablename__ = "credit_balances"

    # prepaidCredits | payAsYouGo, as Microsoft spells it.
    billing_method: Mapped[str] = mapped_column(Text, primary_key=True)
    purchased_quantity: Mapped[float | None] = mapped_column(Float)
    consumed_quantity: Mapped[float | None] = mapped_column(Float)
    remaining_quantity: Mapped[float | None] = mapped_column(Float)
    unit: Mapped[str | None] = mapped_column(Text)
    # Microsoft's ``dataStatus.lastModifiedDateTime``: what the figure is as of.
    provider_as_of: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    partial: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    note: Mapped[str | None] = mapped_column(Text)


class CreditDayStatus(Base):
    """Whether one credit report was actually read for one day.

    This table is what makes an empty page readable. Without it, "no rows for
    Tuesday" could mean nobody spent a credit, or that the call failed, or that
    Microsoft answered ``404 usageDataUnavailable`` — three different things, one
    of which must never be drawn as a zero (``docs/sources/copilot-credits.md``
    → *Rule 5*).

    One row per report per day, replaced on each re-read, so a revision that
    arrives late overwrites the earlier verdict rather than sitting beside it.
    """

    __tablename__ = "credit_day_status"
    __table_args__ = (
        UniqueConstraint("report", "usage_date", name="uq_credit_day_status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # service | user | group | funding | user_detail
    report: Mapped[str] = mapped_column(Text, index=True)
    # The UTC day read. For the monthly funding report this is the first of the
    # month, so one column can hold both grains without a second table.
    usage_date: Mapped[date] = mapped_column(Date, index=True)
    # The read finished and whatever Microsoft had was stored. False means the
    # figures for this day are "not seen", never "none".
    complete: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    rows: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # Microsoft answered 404 with ``usageDataUnavailable``: the source reported
    # no usage. Stated as its own fact, because it is not a zero.
    data_unavailable: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false"
    )
    # Why the read did not finish. Set only when something went wrong, so that
    # a non-empty error always means a failure.
    error: Mapped[str | None] = mapped_column(Text)
    # Something worth saying about a read that *did* finish — the month-end
    # detail window giving up its last second, for instance. Kept apart from
    # ``error`` on purpose: a caveat filed as an error makes a good read look
    # like a bad one everywhere it is shown.
    note: Mapped[str | None] = mapped_column(Text)
    provider_as_of: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class CreditServiceDay(Base):
    """Credits consumed per service on one completed UTC day.

    ``cowork`` is the only service that has ever appeared here. Another one is
    stored verbatim and marked partial rather than being counted as Cowork.
    """

    __tablename__ = "credit_service_days"
    __table_args__ = (
        UniqueConstraint("usage_date", "service_id", name="uq_credit_service_day"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    usage_date: Mapped[date] = mapped_column(Date, index=True)
    service_id: Mapped[str] = mapped_column(Text, index=True)
    consumed_quantity: Mapped[float | None] = mapped_column(Float)
    unit: Mapped[str | None] = mapped_column(Text)
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    partial: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    note: Mapped[str | None] = mapped_column(Text)


class CreditUserDay(Base):
    """Credits one person consumed on one completed UTC day.

    ``user_id`` is the Entra object id, the same string as
    :attr:`Conversation.user_id`, so this joins to activity without a lookup.
    Documented as delegated-only by Microsoft; it answers app-only, which is
    what makes a tenant-wide per-person figure possible at all.
    """

    __tablename__ = "credit_user_days"
    __table_args__ = (
        UniqueConstraint("usage_date", "user_id", name="uq_credit_user_day"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    usage_date: Mapped[date] = mapped_column(Date, index=True)
    user_id: Mapped[str] = mapped_column(Text, index=True)
    consumed_quantity: Mapped[float | None] = mapped_column(Float)
    unit: Mapped[str | None] = mapped_column(Text)
    # Microsoft's own count of billing sessions. Not a count of tasks: a task
    # can span sessions and a session can cover more than one.
    session_count: Mapped[int | None] = mapped_column(Integer)
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    partial: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    note: Mapped[str | None] = mapped_column(Text)


class CreditGroupDay(Base):
    """Credits consumed by one spending-policy group on one completed UTC day.

    **Never summed to a tenant total.** A person in two policy groups is counted
    in both, so adding these rows up double-counts them; the tenant total comes
    from the balance and the funding report, which are the two places Microsoft
    publishes one (``docs/sources/copilot-credits.md`` → *Rule 4*). A test
    enforces this, because it is the kind of arithmetic that looks obviously
    right and is wrong.
    """

    __tablename__ = "credit_group_days"
    __table_args__ = (
        UniqueConstraint("usage_date", "group_id", name="uq_credit_group_day"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    usage_date: Mapped[date] = mapped_column(Date, index=True)
    group_id: Mapped[str] = mapped_column(Text, index=True)
    consumed_quantity: Mapped[float | None] = mapped_column(Float)
    unit: Mapped[str | None] = mapped_column(Text)
    session_count: Mapped[int | None] = mapped_column(Integer)
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    partial: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    note: Mapped[str | None] = mapped_column(Text)


class CreditFundingMonth(Base):
    """How one billing month's credits were funded, one row per funding class.

    Four classes, measured: ``prepaid``, ``payAsYouGo``, ``overage`` and
    ``nonBillable``. **This is the only place overage is reported** — the balance
    does not carry it and no sum of the other reports produces it — so an overage
    figure that did not come from here did not come from Microsoft.

    ``non_billable`` matters for the opposite reason: it is consumption that no
    pool paid for, so it must never be subtracted from a paid balance.
    """

    __tablename__ = "credit_funding_months"
    __table_args__ = (
        UniqueConstraint(
            "period_month", "funding_class", name="uq_credit_funding_month"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # "YYYY-MM", which is the selector the API takes and rejects anything else
    # for. Text rather than a date because it is a billing bucket and not a day;
    # storing the first of the month would invite somebody to read it as one.
    period_month: Mapped[str] = mapped_column(Text, index=True)
    funding_class: Mapped[str] = mapped_column(Text, index=True)
    consumed_quantity: Mapped[float | None] = mapped_column(Float)
    unit: Mapped[str | None] = mapped_column(Text)
    # ``dataStatus.latestSourceDateTime``. October's was stamped before October
    # ended, so a closed month's watermark is not proof the month is final.
    provider_as_of: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    partial: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    note: Mapped[str | None] = mapped_column(Text)


class CreditUserService(Base):
    """What one person spent credits on, per service, on one UTC day.

    From the per-person detail report, whose service identifier is ``id`` and
    not ``serviceId`` — the same thing under a different name from the one the
    daily service report uses. Measured, and the reason nothing shares a parser
    between the two.
    """

    __tablename__ = "credit_user_services"
    __table_args__ = (
        UniqueConstraint(
            "usage_date", "user_id", "service_id", name="uq_credit_user_service"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    usage_date: Mapped[date] = mapped_column(Date, index=True)
    user_id: Mapped[str] = mapped_column(Text, index=True)
    service_id: Mapped[str] = mapped_column(Text, index=True)
    consumed_quantity: Mapped[float | None] = mapped_column(Float)
    unit: Mapped[str | None] = mapped_column(Text)
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    partial: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    note: Mapped[str | None] = mapped_column(Text)


class CreditSession(Base):
    """One billing session: credits with a start and an end.

    This is the finest grain Microsoft publishes and the only one that can be
    matched to a task, because it is the only one that carries times. Phase 8c
    matches a session to a Cowork task by overlap — 17 of 18 measured sessions
    overlapped exactly one conversation — and apportions by working time only
    when the overlap is ambiguous, labelling that figure an estimate.

    ``source_session_id`` is stored and **never joined on**. It is a GUID, and 18
    sessions were checked against seven candidate keys in the interaction history
    and the audit records — the conversation id, the thread id, message ids, task
    ids, and every GUID in either — with nothing matching any of them. Keeping
    the value costs nothing and may mean something later; joining on it would be
    a guess dressed up as a key.
    """

    __tablename__ = "credit_sessions"

    # Microsoft's ``id`` for the billing session.
    session_id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = mapped_column(Text, index=True)
    source_session_id: Mapped[str | None] = mapped_column(Text)
    # ``firstActivityDateTime`` / ``lastActivityDateTime``.
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), index=True
    )
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    consumed_quantity: Mapped[float | None] = mapped_column(Float)
    unit: Mapped[str | None] = mapped_column(Text)
    # The UTC day whose read produced this row, so a re-read can replace a day's
    # sessions wholesale without touching another day's.
    usage_date: Mapped[date] = mapped_column(Date, index=True)
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    partial: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    note: Mapped[str | None] = mapped_column(Text)


# --- Spending policies, and who they apply to ---------------------------------
# A spending policy is the cap: how many credits a period may consume, and how
# many of them one person inside it may. Five tables rather than one, because the
# provider serves a policy in five shapes at four grains, and because the
# membership answer has to be reachable without asking Graph about each person.
#
# Three decisions run through all five:
#
# * **The ``@odata.type`` is stored verbatim, every time.** The audience and the
#   two limit shapes are *derived* from it into columns that are cheap to query,
#   and the derivation refuses to guess: an unrecognised type leaves the derived
#   column NULL and says so in ``note``, rather than filing something new under
#   something known.
# * **Unlimited is not zero.** ``*_unlimited`` is a tri-state: true for an
#   unlimited quantity, false for a limited one carrying a value — which may
#   legitimately be ``0.0``, a cap of nothing — and NULL when the shape was not
#   recognised (``docs/specs/phase-8-cost-and-value.md`` -> 8b.3).
# * **Membership belongs to a group, not to a person.** The transitive members of
#   each assigned group are stored once per group, so a tenant of 20,000 people
#   with three policy groups costs three reads rather than 20,000 (8b.4), and a
#   delta query decides which of those three are worth re-reading at all (8b.5).
class CreditSpendingPolicy(Base):
    """One Copilot spending policy, with its caps and its alert settings.

    Which policy applies to a given person is answered by
    ``worker.policies.policy_for_user`` rather than by a column here. Microsoft
    does not document what happens when somebody is in the audience of two
    policies, so this product reports both and says it cannot tell which binds,
    instead of inventing a precedence rule.
    """

    __tablename__ = "credit_spending_policies"

    policy_id: Mapped[str] = mapped_column(Text, primary_key=True)
    # ``#microsoft.graph.allUsersSpendingPolicy`` or
    # ``#microsoft.graph.selectedGroupsSpendingPolicy``, exactly as sent.
    odata_type: Mapped[str | None] = mapped_column(Text)
    # Derived: ``all_users``, ``selected_groups``, or NULL for a type this
    # product has not seen. NULL says "we do not recognise this", which is a
    # different claim from either answer.
    audience: Mapped[str | None] = mapped_column(Text, index=True)
    display_name: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str | None] = mapped_column(Text)
    # ``billingMethods`` is a single string despite the plural name. Stored as it
    # arrives rather than split on a separator never seen used.
    billing_methods: Mapped[str | None] = mapped_column(Text)
    # ``@odata.etag``. The four sub-resources are re-read only when this changed,
    # or on the daily full sweep.
    etag: Mapped[str | None] = mapped_column(Text)
    created_date_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_modified_date_time: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    # ``periodLimit``: the cap on the whole policy for a billing period.
    period_limit_type: Mapped[str | None] = mapped_column(Text)
    period_limit_value: Mapped[float | None] = mapped_column(Float)
    period_limit_unit: Mapped[str | None] = mapped_column(Text)
    period_limit_unlimited: Mapped[bool | None] = mapped_column(Boolean)
    # ``perUserLimit``: the cap on one person inside it.
    per_user_limit_type: Mapped[str | None] = mapped_column(Text)
    per_user_limit_value: Mapped[float | None] = mapped_column(Float)
    per_user_limit_unit: Mapped[str | None] = mapped_column(Text)
    per_user_limit_unlimited: Mapped[bool | None] = mapped_column(Boolean)
    # ``emailThresholdSettings`` is a single object, not a collection.
    email_alerts_enabled: Mapped[bool | None] = mapped_column(Boolean)
    # The thresholds as returned. An empty list means the provider said there are
    # none; NULL means the setting was not read.
    email_thresholds: Mapped[list | None] = mapped_column(JsonType)
    # Recipient **ids** only. The provider returns a whole directory record per
    # recipient — every proxy address, every phone number — and none of that is
    # needed to say who gets an alert. Names come from ``entra_users`` by id when
    # a screen wants one.
    email_recipient_ids: Mapped[list | None] = mapped_column(JsonType)
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    partial: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    note: Mapped[str | None] = mapped_column(Text)


class CreditPolicyService(Base):
    """One service a spending policy governs.

    A policy governs a service when a row for it exists here, full stop.
    ``state`` is stored and **never interpreted**: one value has ever been
    observed, so comparing it against a guessed string such as ``"enabled"``
    would be this product inventing a vocabulary the provider has not published.
    """

    __tablename__ = "credit_policy_services"
    __table_args__ = (
        UniqueConstraint("policy_id", "service_id", name="uq_credit_policy_service"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    policy_id: Mapped[str] = mapped_column(Text, index=True)
    service_id: Mapped[str] = mapped_column(Text, index=True)
    # Stored verbatim, read by nobody.
    state: Mapped[str | None] = mapped_column(Text)
    parent_status: Mapped[str | None] = mapped_column(Text)
    parent_etag: Mapped[str | None] = mapped_column(Text)
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    note: Mapped[str | None] = mapped_column(Text)


class CreditPolicyGroup(Base):
    """One group in a selected-groups policy's audience.

    An all-users policy has no rows here: asking it for assigned groups answers
    ``404``, which is the provider saying the question does not apply rather than
    that something went wrong.
    """

    __tablename__ = "credit_policy_groups"
    __table_args__ = (
        UniqueConstraint("policy_id", "group_id", name="uq_credit_policy_group"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    policy_id: Mapped[str] = mapped_column(Text, index=True)
    group_id: Mapped[str] = mapped_column(Text, index=True)
    # Best effort, for a screen to show. A group whose name could not be read is
    # still a group whose members count.
    display_name: Mapped[str | None] = mapped_column(Text)
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    note: Mapped[str | None] = mapped_column(Text)


class CreditPolicyGroupMember(Base):
    """One person inside one policy group, transitively.

    Transitively: somebody in a group nested inside a policy group is in that
    policy's audience, and the provider's ``transitiveMembers`` collection is
    what says so. Two policies pointing at the same group share these rows,
    which is why membership hangs off the group and not off the policy.
    """

    __tablename__ = "credit_policy_group_members"
    __table_args__ = (
        UniqueConstraint("group_id", "user_id", name="uq_credit_policy_group_member"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    group_id: Mapped[str] = mapped_column(Text, index=True)
    user_id: Mapped[str] = mapped_column(Text, index=True)
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class CreditPolicyGroupSync(Base):
    """How current one policy group's membership is, and how to check it cheaply.

    ``delta_link`` is the provider's own continuation token for this group's
    membership. It is a change **signal** and nothing more: a delta on
    ``members`` reports direct members, while the stored membership is
    transitive, so applying delta rows as the membership would quietly lose
    everybody inside a newly added nested group. So silence from the delta skips
    that group's member read altogether — the saving 8b.5 asks for — and any
    change sends the collector back to the full transitive read, which is the
    answer that counts.

    NULL ``delta_link`` therefore means "read the whole membership next time",
    never "nothing changed". It is tenant data and is never logged.
    """

    __tablename__ = "credit_policy_group_sync"

    group_id: Mapped[str] = mapped_column(Text, primary_key=True)
    delta_link: Mapped[str | None] = mapped_column(Text)
    # How many members the last full read stored, so a run can report the saving
    # without counting rows.
    members: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # False when the member walk hit its page bound, so the list may be short.
    complete: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false"
    )
    last_full_read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_delta_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(Text)
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class ConversationCredit(Base):
    """What one Cowork task cost in Copilot Credits, and how that was arrived at.

    A separate table from ``conversation_costs`` on purpose. That one is rebuilt
    from the uploaded credit export and shares a person's whole month across
    their tasks by working time. This one is built from Microsoft's own billing
    sessions and matches a session to the task it overlapped. The two are never
    added together or shown as one figure: a measurement and an apportionment
    answer different questions, and ``basis`` says which of the two this row is.
    The uploaded table keeps its rows when the Imports page goes
    (``docs/specs/phase-8-cost-and-value.md`` -> 8d.4).

    ``session_id`` is Microsoft's own billing session id, and it is set only on a
    row that was matched one-to-one. ``source_session_id`` is never joined to
    anything, here or anywhere else: it matched none of the seven candidate
    identifiers it was measured against, and a join on it would be a guess
    dressed up as a key.
    """

    __tablename__ = "conversation_credits"

    conversation_id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = mapped_column(Text, index=True)
    # The day of the billing session that paid for this task, which for a task
    # running over midnight is not always the day the task started.
    usage_date: Mapped[date] = mapped_column(Date, index=True)
    credits: Mapped[float] = mapped_column(Float, default=0)
    unit: Mapped[str | None] = mapped_column(Text)
    # matched_by_time | apportioned_by_working_time. Never a default: a figure
    # whose basis is unknown is not a figure this product shows.
    basis: Mapped[str] = mapped_column(Text, index=True)
    session_id: Mapped[str | None] = mapped_column(Text)
    sessions: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    partial: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    note: Mapped[str | None] = mapped_column(Text)


class Schedule(Base):
    """A recurring Cowork task, recognised from its runs."""

    __tablename__ = "schedules"

    schedule_id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = mapped_column(Text, index=True)
    # scheduled (regular cadence at a consistent time) | repeated
    kind: Mapped[str] = mapped_column(Text)
    brief: Mapped[str | None] = mapped_column(Text)
    fingerprints: Mapped[list | None] = mapped_column(JsonType)
    versions: Mapped[int] = mapped_column(Integer, default=1)
    # hourly | every_n_hours | daily | weekdays | weekly | irregular
    cadence: Mapped[str] = mapped_column(Text)
    cadence_label: Mapped[str] = mapped_column(Text)
    interval_hours: Mapped[float | None] = mapped_column(Float)
    typical_time: Mapped[str | None] = mapped_column(Text)
    runs: Mapped[int] = mapped_column(Integer, default=0)
    first_run: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_run: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    setup_conversation_id: Mapped[str | None] = mapped_column(Text)
    # Sums of two per-run values that are no longer available: how many runs
    # found nothing, and how long the runs worked for
    # (``docs/specs/prompts-only-retention.md``). NULL, never 0 — a schedule
    # reporting 0 empty runs is a claim that every run found something.
    empty_runs: Mapped[int | None] = mapped_column(Integer)
    off_hours_runs: Mapped[int] = mapped_column(Integer, default=0)
    stalled_runs: Mapped[int] = mapped_column(Integer, default=0)
    tool_calls: Mapped[int] = mapped_column(Integer, default=0)
    active_seconds: Mapped[int | None] = mapped_column(Integer)
    excluded: Mapped[bool] = mapped_column(Boolean, default=False)
    suggestion: Mapped[str | None] = mapped_column(Text)


class Finding(Base):
    """One piece of wastage or friction the analysis found, with its evidence."""

    __tablename__ = "findings"

    finding_id: Mapped[str] = mapped_column(Text, primary_key=True)
    # Every kind ``worker/derive.py`` writes, and the whole set that is stored:
    # off_hours | over_frequent | approval_fatigue | stalled | duplicate |
    # never_ran. All six are about a Cowork schedule, run or approval.
    # ``empty_runs`` was a seventh until prompts-only retention: it rested on
    # the wording of Cowork's reply, so it is no longer published and the
    # cleanup deletes the rows rather than recomputing them as zero
    # (``docs/specs/prompts-only-retention.md``).
    # The Wastage page shows one more kind, ``unused_licences``,
    # which is never a row here: it is counted from the licence list when the
    # page asks for it (``api/laggards.py::unused_licence_finding``).
    kind: Mapped[str] = mapped_column(Text, index=True)
    severity: Mapped[str] = mapped_column(Text)  # high | medium | low
    user_id: Mapped[str | None] = mapped_column(Text, index=True)
    schedule_id: Mapped[str | None] = mapped_column(Text)
    conversation_id: Mapped[str | None] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text)
    detail: Mapped[str] = mapped_column(Text)
    suggestion: Mapped[str] = mapped_column(Text)
    # The headline number for sorting: wasted runs, one-at-a-time approvals…
    weight: Mapped[int] = mapped_column(Integer, default=0)
    evidence: Mapped[dict | None] = mapped_column(JsonType)


class EntraUser(Base):
    """A directory user (filtered to enabled members at ingest time)."""

    __tablename__ = "entra_users"

    user_id: Mapped[str] = mapped_column(Text, primary_key=True)
    upn: Mapped[str | None] = mapped_column(Text)
    email: Mapped[str | None] = mapped_column(Text)
    display_name: Mapped[str | None] = mapped_column(Text)
    job_title: Mapped[str | None] = mapped_column(Text)
    company_name: Mapped[str | None] = mapped_column(Text)
    # Indexed because they are slicers: every page can be narrowed by department
    # or country, and the filter bar's own options are a distinct scan of these
    # two columns. Measured on a loaded PostgreSQL, each turns a sequential scan
    # of the directory into an index-only scan (issue #93, migration 0025).
    department: Mapped[str | None] = mapped_column(Text, index=True)
    office_location: Mapped[str | None] = mapped_column(Text)
    country: Mapped[str | None] = mapped_column(Text, index=True)
    manager_id: Mapped[str | None] = mapped_column(Text, index=True)
    account_enabled: Mapped[bool | None] = mapped_column(Boolean)
    user_type: Mapped[str | None] = mapped_column(Text)
    has_copilot_license: Mapped[bool] = mapped_column(Boolean, default=False)
    extension_attribute_1: Mapped[str | None] = mapped_column(Text)
    extension_attribute_2: Mapped[str | None] = mapped_column(Text)
    extension_attribute_3: Mapped[str | None] = mapped_column(Text)
    extension_attribute_4: Mapped[str | None] = mapped_column(Text)
    extension_attribute_5: Mapped[str | None] = mapped_column(Text)
    extension_attribute_6: Mapped[str | None] = mapped_column(Text)
    extension_attribute_7: Mapped[str | None] = mapped_column(Text)
    extension_attribute_8: Mapped[str | None] = mapped_column(Text)
    extension_attribute_9: Mapped[str | None] = mapped_column(Text)
    extension_attribute_10: Mapped[str | None] = mapped_column(Text)
    extension_attribute_11: Mapped[str | None] = mapped_column(Text)
    extension_attribute_12: Mapped[str | None] = mapped_column(Text)
    extension_attribute_13: Mapped[str | None] = mapped_column(Text)
    extension_attribute_14: Mapped[str | None] = mapped_column(Text)
    extension_attribute_15: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class LicensedUser(Base):
    """Snapshot of users currently holding a configured Copilot SKU."""

    __tablename__ = "licensed_users"

    user_id: Mapped[str] = mapped_column(Text, primary_key=True)
    captured_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class LicenseSnapshot(Base):
    """A completed UTC observation, including genuinely empty assignments."""

    __tablename__ = "license_snapshots"
    recorded_date: Mapped[date] = mapped_column(Date, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(Text, primary_key=True)
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class LicenseAssignment(Base):
    """Only the join key and the department seen in that same refresh."""

    __tablename__ = "license_assignments"
    recorded_date: Mapped[date] = mapped_column(Date, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = mapped_column(Text, primary_key=True)
    department: Mapped[str | None] = mapped_column(Text)


class LicenseCount(Base):
    """Time-series of Copilot license totals (from subscribedSkus)."""

    __tablename__ = "license_counts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    recorded_date: Mapped[date] = mapped_column(Date, index=True)
    # Which subscription this day's row came from. More than one SKU can grant
    # Copilot, so a day is several rows and a reader has to sum them; without
    # these two a tenant with two Copilot subscriptions cannot tell which of
    # them holds the spare seats. Nullable because rows collected before
    # migration 0016 never recorded it and nothing can recover it.
    sku_id: Mapped[str | None] = mapped_column(Text)
    sku_name: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str | None] = mapped_column(Text)
    enabled: Mapped[int] = mapped_column(Integer, default=0)
    allocated: Mapped[int] = mapped_column(Integer, default=0)
    available: Mapped[int] = mapped_column(Integer, default=0)
    suspended: Mapped[int] = mapped_column(Integer, default=0)
    warning: Mapped[int] = mapped_column(Integer, default=0)
    locked_out: Mapped[int] = mapped_column(Integer, default=0)


class AppConfig(Base):
    """Single-row admin settings. Client secret stored Fernet-encrypted."""

    __tablename__ = "app_config"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    tenant_id: Mapped[str | None] = mapped_column(Text)
    client_id: Mapped[str | None] = mapped_column(Text)
    client_secret_encrypted: Mapped[str | None] = mapped_column(Text)
    # Manual override for Copilot licence detection. Empty means "detect",
    # which asks the tenant which SKUs carry the Graph-grounded chat service
    # plan (see worker.licensing) and is right for almost every tenant.
    copilot_sku_ids: Mapped[list[str]] = mapped_column(StrArray, default=list)
    report_access_group_id: Mapped[str | None] = mapped_column(Text)
    # Membership of this group unlocks the organisation-wide view. Blank means
    # the org view is open to everyone who can sign in, which is how the app
    # behaved before the personal view existed. Kept separate from
    # report_access_group_id: that one decides who may open the report at all,
    # and repurposing it would hand a personal view to people a tenant had
    # deliberately excluded.
    org_view_group_id: Mapped[str | None] = mapped_column(Text)
    # Executives: the executive pages only (Overview, Adoption, Cost summary),
    # which carry totals and trends but no names, prompts or answers. Blank
    # admits nobody beyond the organisation-view group, which sees them too.
    exec_view_group_id: Mapped[str | None] = mapped_column(Text)
    # Prompt readers: on top of the organisation view, may read other people's
    # prompts and search their text (issue #4) — prompts are the only wording
    # there is to read. Without it the
    # organisation view shows scores, labels and summaries but no wording.
    # Blank admits nobody.
    prompt_reader_group_id: Mapped[str | None] = mapped_column(Text)
    # Membership of this group grants administrator rights, so admin does not
    # have to be a shared username and password. Blank grants admin to nobody:
    # unlike the org view, administration fails closed.
    admin_group_id: Mapped[str | None] = mapped_column(Text)
    # Set only by a demo seed: the seeded directory user the local admin account
    # stands in for, so the personal pages can be opened without an Entra
    # sign-in. Cleared when demo data is cleared. See scripts.seed_demo.
    demo_persona_user_id: Mapped[str | None] = mapped_column(Text)
    backfill_days: Mapped[int] = mapped_column(Integer, default=30)
    # How many of those collected days to **analyse**. Collection and analysis
    # have separate lookbacks on purpose: collection is cheap and counts
    # everything, analysis costs a model call per conversation, so an
    # administrator can take a year of history and judge the last month of it.
    # Blank means analyse everything that was collected.
    # (``docs/consolidation.md`` → *Collection and analysis volume*.)
    analysis_backfill_days: Mapped[int | None] = mapped_column(Integer)
    # --- what gets analysed (docs/consolidation.md → Collection and analysis volume) ---
    # "everything" (the default) or "sample". Collection gathers every
    # conversation from every licensed user and counts it whatever this says;
    # this decides only how many of them are sent to the model. Sample mode
    # keeps cost growing with the number of people rather than with how busy
    # they are, and still gives everybody coaching.
    analysis_scope: Mapped[str] = mapped_column(
        Text, default="everything", server_default="everything"
    )
    # Sample mode: at most this many conversations per person per week, newest
    # first. Ignored when the scope is "everything".
    analysis_sample_per_week: Mapped[int] = mapped_column(
        Integer, default=10, server_default="10"
    )
    # --- Azure OpenAI (analysis engine) ---
    # Endpoint + deployment are plain config; the key is encrypted.
    aoai_endpoint: Mapped[str | None] = mapped_column(Text)
    aoai_deployment: Mapped[str | None] = mapped_column(Text, default="gpt-5.4-mini")
    aoai_key_encrypted: Mapped[str | None] = mapped_column(Text)
    # How many calls one conversation costs: "merged" (default) judges the
    # brief and the governance flags in a single call; "split" asks for the
    # flags in a second, governance-only call. Carried over from the Prompt
    # Analyser, where split exists so the sensitivity half can be pointed at a
    # cheaper model or an external service. The default is merged because two
    # calls cost roughly twice as much for the same answer.
    analysis_mode: Mapped[str] = mapped_column(
        Text, default="merged", server_default="merged"
    )
    # Friendly schedule: run the incremental collection every N hours (1..24).
    schedule_interval_hours: Mapped[int] = mapped_column(Integer, default=24)
    # --- How the organisation works (schedule and wastage analysis) ---
    # IANA zone used to read run times as local times. One tenant-wide zone:
    # per-person zones need MailboxSettings.Read, which this app doesn't ask for.
    time_zone: Mapped[str] = mapped_column(Text, default="UTC", server_default="UTC")
    # Hours past midnight, in half-hour steps: 8.5 is 08:30 and 24 is midnight
    # at the end of the day. Float rather than Integer since migration 0030,
    # because "we start at half eight" is how a working day is actually
    # described and rounding it to 8 or 9 moved every off-hours verdict by up
    # to an hour (worker.derive.is_off_hours).
    work_start_hour: Mapped[float] = mapped_column(Float, default=8, server_default="8")
    work_end_hour: Mapped[float] = mapped_column(Float, default=18, server_default="18")
    # Monday = 0.
    work_days: Mapped[list | None] = mapped_column(JsonType)
    # A gap between messages longer than this is waiting, not working.
    waiting_threshold_minutes: Mapped[int] = mapped_column(
        Integer, default=10, server_default="10"
    )
    # Tasks whose opening prompt contains any of these (case-insensitive) are
    # test or demo activity and are left out of every figure.
    exclusion_phrases: Mapped[list | None] = mapped_column(JsonType)
    # A use case done separately by at least this many people is suggested for
    # centralising (see worker.opportunities).
    opportunity_min_people: Mapped[int] = mapped_column(
        Integer, default=3, server_default="3"
    )
    # The executive pages name a use case only when at least this many people
    # do it, so a niche use case can't point at the one or two people behind it.
    exec_use_case_min_people: Mapped[int] = mapped_column(
        Integer, default=5, server_default="5"
    )
    # The smallest group the product will report on. Departments below it are
    # folded together on the executive pages, and the team and organisation
    # figures on How you compare are withheld, so a small group's average plus
    # the viewer's own figure can't be read as one colleague's. The floor of 3
    # is enforced in api/schemas.py: below it an average all but names someone.
    min_group_size: Mapped[int] = mapped_column(
        Integer, default=5, server_default="5"
    )
    # --- cost and credits ---
    # Azure subscriptions holding the Copilot pay-as-you-go billing policies.
    azure_subscription_ids: Mapped[list | None] = mapped_column(JsonType)
    # Only these resource groups count as Copilot spend; empty means all.
    cost_resource_groups: Mapped[list | None] = mapped_column(JsonType)
    # Meter categories containing any of these count as Copilot spend.
    cost_meter_keywords: Mapped[list | None] = mapped_column(JsonType)
    # Trailing days re-read on each collection (cost restates as it settles).
    cost_window_days: Mapped[int] = mapped_column(Integer, default=10, server_default="10")
    # What one Copilot Credit costs you. Blank: implied from Azure cost and
    # pay-as-you-go credits for the same month, when both are loaded.
    credit_price: Mapped[float | None] = mapped_column(Float)
    cost_currency: Mapped[str | None] = mapped_column(Text)
    # --- customer branding (docs/specs/customer-branding.md) ---
    # Shown beside the product's own marks, never instead of them.
    org_display_name: Mapped[str | None] = mapped_column(Text)
    # One seed colour, normalised "#rrggbb". The eleven-stop light and dark
    # ramps are derived from it on read (shared.branding) and never stored, so
    # there is one place a colour decision lives.
    brand_primary_hex: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    updated_by: Mapped[str | None] = mapped_column(Text)


class IngestState(Base):
    """Per-key watermark + last status for incremental ingest/observability."""

    __tablename__ = "ingest_state"

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    watermark: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_status: Mapped[str | None] = mapped_column(Text)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    detail: Mapped[dict | None] = mapped_column(JsonType)


class CollectionCoverage(Base):
    """Gap-free successful interaction reads, committed with their messages.

    Overlapping spans merge; disjoint spans remain separate. No activity date or
    old watermark is promoted to collection evidence. Bounds are UTC instants,
    exclusive as sent to Graph, and do not guarantee upstream completeness.
    """

    __tablename__ = "collection_coverage"

    user_id: Mapped[str] = mapped_column(Text, primary_key=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    ended_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class JobRun(Base):
    """One record per ingestion/backfill run for observability."""

    __tablename__ = "job_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_name: Mapped[str] = mapped_column(Text, index=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(Text, default="running")
    stats: Mapped[dict | None] = mapped_column(JsonType)


class AppUser(Base):
    """Local login account for the password gate."""

    __tablename__ = "app_users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(Text, unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(Text)
    role: Mapped[str] = mapped_column(Text, default="viewer")  # admin | viewer
    # Optional, for evaluation without Entra: a reporting view this password
    # account gets (user | exec | org) and the directory user it stands in for on
    # the personal pages. Both blank, as on any real install, grants nothing
    # beyond the role. Set only by scripts/local_account.py, never by a request.
    view_scope: Mapped[str | None] = mapped_column(Text)
    persona_user_id: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class BrandingAsset(Base):
    """An uploaded customer logo.

    Deliberately NOT columns on ``app_config``. That row is read via
    ``session.get(AppConfig, 1)`` on nearly every request — including the
    public, pre-sign-in ``GET /auth/config`` — and ``session.get()`` loads every
    column, so two 1 MB images there would turn the hottest read in the app into
    a 2 MB one. A separate table also makes "remove the dark logo" a single
    DELETE instead of three column-nullings that have to stay consistent.
    """

    __tablename__ = "branding_asset"

    # "light" | "dark" — the background the logo is meant to sit on.
    variant: Mapped[str] = mapped_column(Text, primary_key=True)
    mime: Mapped[str] = mapped_column(Text)
    content: Mapped[bytes] = mapped_column(LargeBinary)
    # First 16 hex chars of sha256(sanitised bytes). Serves as the ETag and as
    # the ?v= cache-buster, so replacing a logo changes its URL and the browser
    # fetches the new one instead of showing the old one indefinitely.
    etag: Mapped[str] = mapped_column(Text)
    byte_size: Mapped[int] = mapped_column(Integer, default=0)
    # Admin preference, pre-ticked when the browser measures the logo as dark:
    # render it on a soft white plate when it sits on a dark background.
    needs_light_plate: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    updated_by: Mapped[str | None] = mapped_column(Text)


class PromptFrustration(Base):
    """Whether one prompt complained at Copilot, and whether it corrected it.

    Two independent findings about one typed prompt
    (``docs/specs/frustrated-prompts.md``), each ``present``, ``absent`` or
    ``not_assessable``. Never a change to the Brief score: a person can be
    short with Copilot in a well-written brief and polite in a hopeless one.

    Keyed by (conversation_id, message_id) and deliberately NOT columns on
    :class:`Message`, for the reason :class:`MessageAnalysis` gives: that table
    is rebuilt from Graph after every collection, so a finding stored there
    would be thrown away by the next ingest. It is also a separate table from
    :class:`MessageAnalysis`, which the Brief writer replaces wholesale for
    every conversation it re-judges — a finding kept there would be deleted by
    a re-run of an analysis that knows nothing about it.

    **No ``user_id`` and no ``tenant_id``.** Who a prompt belongs to is read by
    joining :class:`Message`, which is the one place identity is settled
    (``api/observed_usage.py``: complete identity joins never use a message id
    alone). Copying the owner here would be a second answer to that question
    and no way to tell which was right.

    ``context_updated_at`` and ``context_message_count`` are what make a
    finding say whether it is still about the exchange as it stands now: the
    newest ``ingested_at`` and the row count over this conversation's messages
    up to and including the target (``worker.frustration.current_condition``
    renders the same prefix in SQL). A message arriving or disappearing earlier
    in the conversation moves one of the two, and the finding reads as pending
    again rather than as a current answer about a conversation that has since
    changed. ``input_hash`` is a separate idea and does a separate job: it
    decides whether the model is asked again, so an unchanged re-run pays
    nothing.

    Verbatim wording lives only under keys called ``quote`` inside
    ``evidence`` — ``api/redact.py`` hides wording by field name, and
    ``evidence`` itself means the counts and references an organisation viewer
    is meant to see. One name, one meaning.
    """

    __tablename__ = "prompt_frustration"

    conversation_id: Mapped[str] = mapped_column(Text, primary_key=True)
    message_id: Mapped[str] = mapped_column(Text, primary_key=True)
    # ok | failed | language_not_validated. ``ok`` is a finished assessment,
    # including one that concluded "not assessable"; ``language_not_validated``
    # is the language boundary and is owed nothing further (shared.language).
    status: Mapped[str] = mapped_column(
        Text, default="ok", server_default="ok", index=True
    )
    error: Mapped[str | None] = mapped_column(Text)
    # present | absent | not_assessable, independently. NULL only when nothing
    # was assessed at all (a failure, or the language gate): a NULL is "no
    # finding", which is not the same claim as "not assessable".
    frustration: Mapped[str | None] = mapped_column(Text, index=True)
    correction: Mapped[str | None] = mapped_column(Text, index=True)
    input_hash: Mapped[str | None] = mapped_column(Text)
    # worker.frustration.VERSION. Findings are not comparable across versions.
    classifier_version: Mapped[str | None] = mapped_column(Text)
    model: Mapped[str | None] = mapped_column(Text)
    analysed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    # The validated references and quotations the finding rests on, and the
    # reason a dimension was not assessable. Wording only under ``quote``.
    evidence: Mapped[dict | None] = mapped_column(JsonType)
    language: Mapped[str | None] = mapped_column(Text, index=True)
    language_basis: Mapped[str | None] = mapped_column(Text)
    # The context watermark described above. Nullable because a row written
    # before its prefix could be read has no claim to being current.
    context_updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    context_message_count: Mapped[int | None] = mapped_column(Integer)


# Register the independent derived-usage tables with the same metadata. Imported
# last because their portable JSON type is declared above.
from shared.usage_models import (  # noqa: E402,F401
    UsageAccountAlias, UsageAccountScope, UsageCandidate, UsageControl,
    UsageInvalidatedDay, UsageObservation, UsagePrompt, UsagePromptSource,
    UsageRevision, UsageSourceRead, UsageSourceRecord, UsageReadStaging, UsageReportScope,
)


# One shared SQL expression, including identical bind parameters in GROUP BY.
APP_LABEL = conversation_app_label(report_app_sql(case(
    (Conversation.app_name.is_not(None), Conversation.app_name),
    (Conversation.is_cowork.is_(True), "Cowork"),
    else_=UNKNOWN_APP,
)), Conversation.conversation_id, Conversation.user_id)
