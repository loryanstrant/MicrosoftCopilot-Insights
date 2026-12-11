"""Versioned usage evidence, independent of content and Cowork rollups."""
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Index, Integer, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from shared.db import Base
from shared.models import JsonType


class UsageSourceRecord(Base):
    """Immutable source envelope; a changed source record is a new version."""

    __tablename__ = "usage_source_records"
    __table_args__ = (UniqueConstraint("fingerprint", name="uq_usage_source_fingerprint"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    fingerprint: Mapped[str] = mapped_column(Text)
    tenant_id: Mapped[str] = mapped_column(Text, index=True)
    source: Mapped[str] = mapped_column(Text)
    source_id: Mapped[str] = mapped_column(Text)
    account_id: Mapped[str | None] = mapped_column(Text)
    payload: Mapped[dict] = mapped_column(JsonType)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class UsageObservation(Base):
    """Every successful reread's observation time, without duplicating envelopes."""

    __tablename__ = "usage_observations"
    record_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)


class UsageAccountAlias(Base):
    """Verified historical directory mapping; never inferred from current UPN."""

    __tablename__ = "usage_account_aliases"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tenant_id: Mapped[str] = mapped_column(Text, index=True)
    upn: Mapped[str] = mapped_column(Text)
    user_id: Mapped[str] = mapped_column(Text)
    valid_from: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    valid_until: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    evidence: Mapped[str] = mapped_column(Text)


class UsageAccountScope(Base):
    """Proven historic product population, not today's licence snapshot."""

    __tablename__ = "usage_account_scopes"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tenant_id: Mapped[str] = mapped_column(Text, index=True)
    user_id: Mapped[str] = mapped_column(Text, index=True)
    valid_from: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    valid_until: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    evidence: Mapped[str] = mapped_column(Text)


class UsageRevision(Base):
    """Restartable staging cursor; ready revisions can be selected atomically."""

    __tablename__ = "usage_revisions"
    revision: Mapped[str] = mapped_column(Text, primary_key=True)
    rule_version: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(Text, default="building")
    cursor: Mapped[int] = mapped_column(Integer, default=0)
    highwater: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    validation: Mapped[dict | None] = mapped_column(JsonType)


class UsageControl(Base):
    """One atomic publication pointer; validation mode is deliberately the default."""

    __tablename__ = "usage_control"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    comparison_revision: Mapped[str | None] = mapped_column(Text)
    active_revision: Mapped[str | None] = mapped_column(Text)
    previous_revision: Mapped[str | None] = mapped_column(Text)
    reporting_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")


class UsageCandidate(Base):
    """One source reference, including rejected/missing flags for diagnostics."""

    __tablename__ = "usage_candidates"
    __table_args__ = (
        Index("ix_usage_candidate_identity", "revision", "identity"),
        Index("ix_usage_candidate_record", "revision", "record_id"),
    )
    revision: Mapped[str] = mapped_column(Text, primary_key=True)
    record_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ordinal: Mapped[int] = mapped_column(Integer, primary_key=True)
    identity: Mapped[str | None] = mapped_column(Text)
    tenant_id: Mapped[str] = mapped_column(Text)
    user_id: Mapped[str | None] = mapped_column(Text)
    thread_id: Mapped[str | None] = mapped_column(Text)
    message_id: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text)
    reason: Mapped[str | None] = mapped_column(Text)
    product_scope: Mapped[bool] = mapped_column(Boolean, default=False)
    population_scope: Mapped[bool] = mapped_column(Boolean, default=False)
    report_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    app_label: Mapped[str | None] = mapped_column(Text)
    host: Mapped[str | None] = mapped_column(Text)
    content_available: Mapped[bool] = mapped_column(Boolean, default=False)
    metadata_: Mapped[dict | None] = mapped_column("metadata", JsonType)


class UsagePrompt(Base):
    """A canonical observed prompt, never a manufactured History Message."""

    __tablename__ = "usage_prompts"
    __table_args__ = (
        UniqueConstraint("revision", "tenant_id", "user_id", "thread_id", "message_id", name="uq_usage_prompt_identity"),
        Index("ix_usage_prompt_report", "revision", "valid", "report_at"),
        Index("ix_usage_prompt_owner", "revision", "user_id", "thread_id"),
    )
    revision: Mapped[str] = mapped_column(Text, primary_key=True)
    identity: Mapped[str] = mapped_column(Text, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(Text)
    user_id: Mapped[str] = mapped_column(Text)
    thread_id: Mapped[str] = mapped_column(Text)
    message_id: Mapped[str] = mapped_column(Text)
    conversation_key: Mapped[str] = mapped_column(Text)
    valid: Mapped[bool] = mapped_column(Boolean)
    reason: Mapped[str | None] = mapped_column(Text)
    history: Mapped[bool] = mapped_column(Boolean)
    audit: Mapped[bool] = mapped_column(Boolean)
    content_available: Mapped[bool] = mapped_column(Boolean)
    report_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    time_basis: Mapped[str] = mapped_column(Text)
    app: Mapped[str] = mapped_column(Text)
    app_status: Mapped[str] = mapped_column(Text)
    usage_eligible: Mapped[bool] = mapped_column(Boolean)
    metadata_: Mapped[dict | None] = mapped_column("metadata", JsonType)


class UsagePromptSource(Base):
    """All supporting source references, including contradictory type evidence."""

    __tablename__ = "usage_prompt_sources"
    revision: Mapped[str] = mapped_column(Text, primary_key=True)
    identity: Mapped[str] = mapped_column(Text, primary_key=True)
    record_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ordinal: Mapped[int] = mapped_column(Integer, primary_key=True)


class UsageInvalidatedDay(Base):
    """Both old and new UTC days when late History moves a prompt."""

    __tablename__ = "usage_invalidated_days"
    revision: Mapped[str] = mapped_column(Text, primary_key=True)
    day: Mapped[str] = mapped_column(Text, primary_key=True)


class UsageSourceRead(Base):
    """Completed or failed independent source reads; success never means completeness."""

    __tablename__ = "usage_source_reads"
    __table_args__ = (Index("ix_usage_read_scope", "tenant_id", "source", "account_id", "started_at", "ended_at"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tenant_id: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(Text)
    account_id: Mapped[str] = mapped_column(Text, default="")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(Text)
    records: Mapped[int | None] = mapped_column(Integer)


class UsageReadStaging(Base):
    """Unpublished network pages. Only a complete read is promoted to evidence."""

    __tablename__ = "usage_read_staging"
    read_id: Mapped[str] = mapped_column(Text, primary_key=True)
    ordinal: Mapped[int] = mapped_column(Integer, primary_key=True)
    payload: Mapped[dict] = mapped_column(JsonType)
    staged_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class UsageReportScope(Base):
    """Verified eligibility for Usage/location exclusions, not host inference."""

    __tablename__ = "usage_report_scope"
    tenant_id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = mapped_column(Text, primary_key=True)
    thread_id: Mapped[str] = mapped_column(Text, primary_key=True)
    message_id: Mapped[str] = mapped_column(Text, primary_key=True)
    eligible: Mapped[bool] = mapped_column(Boolean, default=False)
    evidence: Mapped[str] = mapped_column(Text)
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
