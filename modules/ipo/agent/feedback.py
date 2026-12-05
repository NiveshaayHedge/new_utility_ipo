"""Approve / Reject handling. A rejection must carry feedback (a blank
rejection teaches nothing); a rejection may request regeneration, which
re-queues the filing with the review attached and runs it straight away."""
from __future__ import annotations

import logging
import threading
from datetime import datetime, timezone

from database import get_session
from modules.ipo.agent import config as cfg, detector, memory, scheduler
from modules.ipo.agent.models import TwoPager, TwoPagerReview
from modules.ipo.agent.schemas import SECTION_LABELS

logger = logging.getLogger(__name__)

_RATINGS = ('good', 'bad', 'missing', '')


class ReviewError(ValueError):
    pass


def _clean_section_feedback(raw) -> dict:
    out = {}
    if not isinstance(raw, dict):
        return out
    for k, v in raw.items():
        if k not in SECTION_LABELS or not isinstance(v, dict):
            continue
        rating = (v.get('rating') or '').strip().lower()
        comment = (v.get('comment') or '').strip()
        if rating not in _RATINGS:
            rating = ''
        if rating or comment:
            out[k] = {'rating': rating, 'comment': comment[:2000]}
    return out


def submit_review(two_pager_id: int, reviewer_email: str, reviewer_name: str | None, payload: dict) -> dict:
    decision = (payload.get('decision') or '').strip().lower()
    if decision not in ('approve', 'reject'):
        raise ReviewError("decision must be 'approve' or 'reject'")
    overall = (payload.get('overall_feedback') or '').strip()
    section_feedback = _clean_section_feedback(payload.get('section_feedback'))
    tags = [t for t in (payload.get('tags') or []) if t in cfg.REVIEW_TAGS]
    regenerate = bool(payload.get('regenerate')) and decision == 'reject'
    company_verdict = (payload.get('company_verdict') or '').strip().lower() or None
    if company_verdict not in (None, 'accept', 'hold', 'reject'):
        raise ReviewError('company_verdict must be accept, hold or reject')
    company_reason = (payload.get('company_verdict_reason') or '').strip() or None
    if company_verdict == 'reject' and not company_reason:
        raise ReviewError('a company Reject needs one line on why')
    if decision == 'reject':
        has_detail = bool(overall) or any(v.get('comment') or v.get('rating') in ('bad', 'missing') for v in section_feedback.values())
        if not has_detail:
            raise ReviewError('a rejection needs feedback: say what was wrong or missing')

    db = get_session()
    try:
        tp = db.query(TwoPager).get(two_pager_id)
        if tp is None:
            raise ReviewError('two-pager not found')
        if tp.status == 'superseded':
            raise ReviewError('this version has been superseded; review the latest version')
        rv = TwoPagerReview(two_pager_id=tp.id, filing_id=tp.filing_id, reviewer_email=reviewer_email,
                            reviewer_name=reviewer_name, decision=decision, overall_feedback=overall or None,
                            section_feedback=section_feedback or None, tags=tags or None, regenerate=regenerate,
                            company_verdict=company_verdict, company_verdict_reason=company_reason)
        db.add(rv)
        tp.status = 'approved' if decision == 'approve' else ('regeneration_required' if regenerate else 'rejected')
        tp.reviewed_at = datetime.now(timezone.utc)
        tp.reviewed_by = reviewer_name or reviewer_email
        db.flush()
        if regenerate:
            detector.requeue_for_regeneration(db, tp.filing_id, tp.id)
        db.commit()
        review_id, filing_id, new_status = rv.id, tp.filing_id, tp.status
    finally:
        db.close()

    threading.Thread(target=memory.distil_review, args=(review_id,), daemon=True, name=f'distil-{review_id}').start()
    if regenerate:
        scheduler.run_async(triggered_by=f'regenerate:{reviewer_email}', only_filing_id=filing_id)
    return {'review_id': review_id, 'two_pager_id': two_pager_id, 'status': new_status, 'regenerate': regenerate}
