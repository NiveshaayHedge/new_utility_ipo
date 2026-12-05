"""Agent tables (schema `ipo`). Created idempotently by ensure_tables() at app
startup and mirrored in migrate_db.py per the module convention.

  drhp_filings       one row per company_reports document we have looked at
  two_pagers         one row per generated version of a brief
  two_pager_reviews  one row per Approve/Reject with structured feedback
  agent_lessons      distilled, typed preferences that steer future runs
  agent_runs         node-level audit trail
  agent_settings     small key/value store (last tick, counters)
"""
from datetime import datetime, timezone

from sqlalchemy import (
    Boolean, Column, Date, Float, ForeignKey, Integer, Text, BigInteger,
    UniqueConstraint, Index,
)
from sqlalchemy.dialects.postgresql import JSONB, ARRAY, TIMESTAMP

from database import Base, engine


def _now():
    return datetime.now(timezone.utc)


class DrhpFiling(Base):
    __tablename__ = 'drhp_filings'
    __table_args__ = (
        UniqueConstraint('company_report_id', name='ux_drhp_filings_company_report'),
        Index('ix_drhp_filings_company_key', 'company_key'),
        Index('ix_drhp_filings_status', 'status'),
        {'schema': 'ipo'},
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    company_report_id = Column(Integer, nullable=False)   # ipo.company_reports.id
    company_key = Column(Text, nullable=False)
    company_name = Column(Text, nullable=False)
    report_date = Column(Date)
    doc_kind = Column(Text, nullable=False)                # classifier kind
    doc_label = Column(Text)
    eligible = Column(Boolean, nullable=False, default=False)
    skip_reason = Column(Text)

    sebi_page_url = Column(Text)
    pdf_url = Column(Text)
    dap_url = Column(Text)
    pdf_sha256 = Column(Text)
    pdf_pages = Column(Integer)
    pdf_bytes = Column(BigInteger)
    pdf_s3_url = Column(Text)

    pipeline_source_id = Column(Integer)                   # ipo.ipo_pipeline.source_id
    segment = Column(Text)
    duplicate_of_filing_id = Column(Integer)

    # detected -> skipped | queued -> processing -> generated | failed | duplicate
    status = Column(Text, nullable=False, default='detected')
    attempts = Column(Integer, nullable=False, default=0)
    last_error = Column(Text)
    last_error_node = Column(Text)
    locked_by = Column(Text)
    locked_at = Column(TIMESTAMP(timezone=True))
    next_attempt_at = Column(TIMESTAMP(timezone=True))
    regen_of_two_pager_id = Column(Integer)
    thread_id = Column(Text)

    created_at = Column(TIMESTAMP(timezone=True), default=_now)
    updated_at = Column(TIMESTAMP(timezone=True), default=_now, onupdate=_now)


class TwoPager(Base):
    __tablename__ = 'two_pagers'
    __table_args__ = (
        UniqueConstraint('filing_id', 'version', name='ux_two_pagers_filing_version'),
        Index('ix_two_pagers_company_key', 'company_key'),
        Index('ix_two_pagers_status', 'status'),
        {'schema': 'ipo'},
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    filing_id = Column(Integer, ForeignKey('ipo.drhp_filings.id', ondelete='CASCADE'), nullable=False)
    version = Column(Integer, nullable=False)
    # pending_review | approved | rejected | regeneration_required | superseded
    status = Column(Text, nullable=False, default='pending_review')
    company_key = Column(Text, nullable=False)
    company_name = Column(Text)

    s3_pdf_url = Column(Text)
    s3_json_url = Column(Text)
    s3_md_url = Column(Text)
    brief_json = Column(JSONB, nullable=False)
    moat_verdict = Column(Text)
    action_verdict = Column(Text)
    confidence = Column(Text)
    methodology_json = Column(JSONB)
    quality_json = Column(JSONB)
    page_count = Column(Integer)

    parent_two_pager_id = Column(Integer)
    regen_reason = Column(Text)
    thread_id = Column(Text)
    generated_at = Column(TIMESTAMP(timezone=True), default=_now)
    generation_ms = Column(Integer)
    reviewed_at = Column(TIMESTAMP(timezone=True))
    reviewed_by = Column(Text)
    # what the company is, embedded, so approved briefs can be picked as exemplars by similarity
    company_text = Column(Text)
    company_embedding = Column(ARRAY(Float))


class TwoPagerReview(Base):
    __tablename__ = 'two_pager_reviews'
    __table_args__ = (
        Index('ix_two_pager_reviews_two_pager', 'two_pager_id'),
        {'schema': 'ipo'},
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    two_pager_id = Column(Integer, ForeignKey('ipo.two_pagers.id', ondelete='CASCADE'), nullable=False)
    filing_id = Column(Integer, nullable=False)
    reviewer_email = Column(Text, nullable=False)
    reviewer_name = Column(Text)
    decision = Column(Text, nullable=False)                # approve | reject
    overall_feedback = Column(Text)
    section_feedback = Column(JSONB)                       # {section_key: {rating, comment}}
    tags = Column(ARRAY(Text))
    regenerate = Column(Boolean, default=False)
    company_verdict = Column(Text)                         # accept | hold | reject
    company_verdict_reason = Column(Text)
    lessons_json = Column(JSONB)
    distilled_at = Column(TIMESTAMP(timezone=True))
    distill_error = Column(Text)
    created_at = Column(TIMESTAMP(timezone=True), default=_now)


class AgentLesson(Base):
    __tablename__ = 'agent_lessons'
    __table_args__ = (
        Index('ix_agent_lessons_scope', 'scope'),
        Index('ix_agent_lessons_active', 'active'),
        {'schema': 'ipo'},
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    lesson = Column(Text, nullable=False)
    # research_check | content_rule | style_rule | verdict_calibration | quality_check
    kind = Column(Text, nullable=False)
    # global | section:<key> | industry:<name> | company:<key>
    scope = Column(Text, nullable=False, default='global')
    section_key = Column(Text)
    polarity = Column(Text, default='do')                  # do | dont
    confidence = Column(Float, default=0.5)
    evidence_count = Column(Integer, default=1)
    active = Column(Boolean, default=True)
    superseded_by = Column(Integer)
    source_review_ids = Column(ARRAY(Integer))
    created_by = Column(Text)                              # 'agent' or a user email
    created_at = Column(TIMESTAMP(timezone=True), default=_now)
    updated_at = Column(TIMESTAMP(timezone=True), default=_now, onupdate=_now)
    last_confirmed_at = Column(TIMESTAMP(timezone=True))
    # semantic retrieval + effectiveness tracking
    embedding = Column(ARRAY(Float))
    applied_count = Column(Integer, default=0)
    approved_count = Column(Integer, default=0)
    rejected_count = Column(Integer, default=0)
    last_applied_at = Column(TIMESTAMP(timezone=True))


class AgentRun(Base):
    __tablename__ = 'agent_runs'
    __table_args__ = (
        Index('ix_agent_runs_filing', 'filing_id'),
        {'schema': 'ipo'},
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    filing_id = Column(Integer)
    two_pager_id = Column(Integer)
    thread_id = Column(Text)
    node = Column(Text, nullable=False)
    status = Column(Text, nullable=False)                  # started | ok | error
    started_at = Column(TIMESTAMP(timezone=True), default=_now)
    finished_at = Column(TIMESTAMP(timezone=True))
    duration_ms = Column(Integer)
    error = Column(Text)
    meta = Column(JSONB)


class AgentSetting(Base):
    __tablename__ = 'agent_settings'
    __table_args__ = {'schema': 'ipo'}

    key = Column(Text, primary_key=True)
    value = Column(JSONB)
    updated_at = Column(TIMESTAMP(timezone=True), default=_now, onupdate=_now)


ALL_TABLES = [DrhpFiling.__table__, TwoPager.__table__, TwoPagerReview.__table__,
              AgentLesson.__table__, AgentRun.__table__, AgentSetting.__table__]


def ensure_tables():
    """Idempotently create the agent tables and the checkpoint schema."""
    from sqlalchemy import text
    with engine.connect() as conn:
        conn.execute(text('CREATE SCHEMA IF NOT EXISTS ipo'))
        conn.execute(text('CREATE SCHEMA IF NOT EXISTS ipo_agent'))
        conn.commit()
    Base.metadata.create_all(engine, tables=ALL_TABLES)
    ensure_columns()


def ensure_columns():
    """Columns added after the first deployment (create_all does not alter tables)."""
    from sqlalchemy import text
    stmts = [
        "ALTER TABLE ipo.agent_lessons ADD COLUMN IF NOT EXISTS embedding DOUBLE PRECISION[]",
        "ALTER TABLE ipo.agent_lessons ADD COLUMN IF NOT EXISTS applied_count INTEGER DEFAULT 0",
        "ALTER TABLE ipo.agent_lessons ADD COLUMN IF NOT EXISTS approved_count INTEGER DEFAULT 0",
        "ALTER TABLE ipo.agent_lessons ADD COLUMN IF NOT EXISTS rejected_count INTEGER DEFAULT 0",
        "ALTER TABLE ipo.agent_lessons ADD COLUMN IF NOT EXISTS last_applied_at TIMESTAMPTZ",
        "ALTER TABLE ipo.two_pagers ADD COLUMN IF NOT EXISTS company_text TEXT",
        "ALTER TABLE ipo.two_pagers ADD COLUMN IF NOT EXISTS company_embedding DOUBLE PRECISION[]",
    ]
    with engine.connect() as conn:
        for s in stmts:
            conn.execute(text(s))
        conn.commit()
