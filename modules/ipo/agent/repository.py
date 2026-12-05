"""Read-side helpers shared by the routes and the IPO Status tab."""
from __future__ import annotations

from sqlalchemy import text

from database import get_session
from modules.ipo.agent.models import AgentLesson, DrhpFiling, TwoPager, TwoPagerReview

TWO_PAGER_STATUS_LABELS = {
    'pending_review': 'Pending Review', 'approved': 'Approved', 'rejected': 'Rejected',
    'regeneration_required': 'Regeneration Required', 'superseded': 'Superseded',
}
FILING_STATUS_LABELS = {
    'queued': 'Queued', 'processing': 'Generating', 'failed': 'Failed', 'generated': 'Generated',
    'skipped': 'Not eligible', 'duplicate': 'Duplicate', 'detected': 'Detected',
}


def _iso(v):
    return v.isoformat() if hasattr(v, 'isoformat') else v


def display_status(filing: dict | None, two_pager: dict | None) -> tuple[str, str]:
    """(code, label) a reviewer sees for a company."""
    if two_pager and two_pager.get('status') and two_pager['status'] != 'superseded':
        if filing and filing.get('status') in ('queued', 'processing') and two_pager['status'] == 'regeneration_required':
            return 'regenerating', 'Regenerating'
        return two_pager['status'], TWO_PAGER_STATUS_LABELS.get(two_pager['status'], two_pager['status'])
    if filing:
        st = filing.get('status')
        if st == 'processing':
            return 'generating', 'Generating'
        if st == 'queued':
            return 'queued', 'Queued'
        if st == 'failed':
            return 'failed', 'Failed'
        return st, FILING_STATUS_LABELS.get(st, st)
    return 'none', ''


def latest_by_company() -> dict[str, dict]:
    """company_key -> latest filing + its current two-pager, for the Status tab."""
    db = get_session()
    try:
        rows = db.execute(text("""
            SELECT DISTINCT ON (f.company_key)
                   f.id AS filing_id, f.company_key, f.company_name, f.report_date, f.status AS filing_status,
                   f.attempts, f.last_error, f.last_error_node, f.eligible, f.skip_reason, f.doc_label,
                   t.id AS two_pager_id, t.version, t.status AS tp_status, t.moat_verdict, t.action_verdict,
                   t.confidence, t.generated_at, t.reviewed_by, t.reviewed_at
            FROM ipo.drhp_filings f
            LEFT JOIN LATERAL (
                SELECT * FROM ipo.two_pagers t WHERE t.filing_id = f.id
                ORDER BY (t.status = 'superseded'), t.version DESC LIMIT 1
            ) t ON TRUE
            WHERE f.eligible OR f.status IN ('duplicate', 'generated', 'failed', 'processing', 'queued')
            ORDER BY f.company_key, f.report_date DESC NULLS LAST, f.id DESC
        """)).mappings().all()
        out = {}
        for r in rows:
            d = {k: _iso(v) for k, v in dict(r).items()}
            filing = {'status': d['filing_status']}
            tp = {'status': d['tp_status']} if d.get('two_pager_id') else None
            code, label = display_status(filing, tp)
            d['display_status'], d['display_label'] = code, label
            out[d['company_key']] = d
        return out
    finally:
        db.close()


def two_pager_detail(db, two_pager_id: int, presign=None) -> dict | None:
    tp = db.query(TwoPager).get(two_pager_id)
    if tp is None:
        return None
    f = db.query(DrhpFiling).get(tp.filing_id)
    versions = [{'id': v.id, 'version': v.version, 'status': v.status, 'generated_at': _iso(v.generated_at),
                 'action_verdict': v.action_verdict, 'moat_verdict': v.moat_verdict, 'reviewed_by': v.reviewed_by}
                for v in db.query(TwoPager).filter(TwoPager.filing_id == tp.filing_id).order_by(TwoPager.version.desc()).all()]
    reviews = [{'id': r.id, 'two_pager_id': r.two_pager_id, 'decision': r.decision, 'reviewer': r.reviewer_name or r.reviewer_email,
                'overall_feedback': r.overall_feedback, 'section_feedback': r.section_feedback, 'tags': r.tags,
                'regenerate': r.regenerate, 'company_verdict': r.company_verdict, 'company_verdict_reason': r.company_verdict_reason,
                'created_at': _iso(r.created_at), 'lessons': (r.lessons_json or {}).get('ops') if r.lessons_json else None}
               for r in db.query(TwoPagerReview).filter(TwoPagerReview.filing_id == tp.filing_id)
               .order_by(TwoPagerReview.created_at.desc()).all()]
    m = tp.methodology_json or {}
    return {
        'id': tp.id, 'filing_id': tp.filing_id, 'version': tp.version, 'status': tp.status,
        'status_label': TWO_PAGER_STATUS_LABELS.get(tp.status, tp.status),
        'company_key': tp.company_key, 'company_name': tp.company_name,
        'moat_verdict': tp.moat_verdict, 'action_verdict': tp.action_verdict, 'confidence': tp.confidence,
        'generated_at': _iso(tp.generated_at), 'generation_ms': tp.generation_ms, 'page_count': tp.page_count,
        'reviewed_by': tp.reviewed_by, 'reviewed_at': _iso(tp.reviewed_at), 'regen_reason': tp.regen_reason,
        'parent_two_pager_id': tp.parent_two_pager_id,
        'pdf_url': presign(tp.s3_pdf_url) if presign else tp.s3_pdf_url,
        'md_url': presign(tp.s3_md_url) if presign else tp.s3_md_url,
        'brief': (tp.brief_json or {}).get('brief'), 'screen': (tp.brief_json or {}).get('screen'),
        'findings': (tp.brief_json or {}).get('findings'), 'derived_fields': (tp.brief_json or {}).get('derived_fields'),
        'sources': (tp.brief_json or {}).get('sources'),
        'methodology': {k: m.get(k) for k in ('prompt_version', 'models', 'industry', 'lessons_applied', 'exemplars',
                                                'usage', 'warnings', 'sections_found', 'regen_of', 'pdf')},
        'research_queries': (m.get('research') or {}).get('queries'),
        'quality': tp.quality_json,
        'filing': {'id': f.id, 'report_date': _iso(f.report_date), 'status': f.status, 'sebi_page_url': f.sebi_page_url,
                   'pdf_url': f.pdf_url, 'pdf_pages': f.pdf_pages, 'segment': f.segment, 'attempts': f.attempts,
                   'last_error': f.last_error} if f else None,
        'versions': versions, 'reviews': reviews,
    }


def list_two_pagers(db, status: str | None = None, limit: int = 300) -> list[dict]:
    q = db.query(TwoPager, DrhpFiling.report_date).join(DrhpFiling, DrhpFiling.id == TwoPager.filing_id)
    if status:
        q = q.filter(TwoPager.status == status)
    else:
        q = q.filter(TwoPager.status != 'superseded')
    rows = q.order_by(TwoPager.generated_at.desc()).limit(limit).all()
    return [{'id': t.id, 'filing_id': t.filing_id, 'version': t.version, 'status': t.status,
             'status_label': TWO_PAGER_STATUS_LABELS.get(t.status, t.status), 'company_key': t.company_key,
             'company_name': t.company_name, 'moat_verdict': t.moat_verdict, 'action_verdict': t.action_verdict,
             'confidence': t.confidence, 'generated_at': _iso(t.generated_at), 'report_date': _iso(rd),
             'reviewed_by': t.reviewed_by} for t, rd in rows]


def filings_queue(db, limit: int = 200) -> list[dict]:
    rows = db.query(DrhpFiling).order_by(DrhpFiling.report_date.desc().nullslast(), DrhpFiling.id.desc()).limit(limit).all()
    return [{c.name: _iso(getattr(f, c.name)) for c in DrhpFiling.__table__.columns} for f in rows]


def lessons(db, include_inactive: bool = False) -> list[dict]:
    q = db.query(AgentLesson)
    if not include_inactive:
        q = q.filter(AgentLesson.active.is_(True))
    return [{'id': l.id, 'lesson': l.lesson, 'kind': l.kind, 'scope': l.scope, 'section_key': l.section_key,
             'polarity': l.polarity, 'confidence': l.confidence, 'evidence_count': l.evidence_count, 'active': l.active,
             'superseded_by': l.superseded_by, 'source_review_ids': l.source_review_ids, 'created_by': l.created_by,
             'created_at': _iso(l.created_at), 'last_confirmed_at': _iso(l.last_confirmed_at)}
            for l in q.order_by(AgentLesson.active.desc(), AgentLesson.confidence.desc(), AgentLesson.id.desc()).all()]
