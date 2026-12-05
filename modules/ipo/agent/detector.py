"""New-DRHP detection, eligibility, claim/lease and retry bookkeeping.

Source of truth is `ipo.company_reports` (filled by n8n). Every row of type
DRHP listed on/after START_DATE gets exactly one `drhp_filings` row: eligible
(kind 'drhp') rows are queued, everything else is recorded as skipped so it is
never re-examined. The company key is the Python port of `company_norm` used
by the Status tab, so the same company lines up across tables."""
from __future__ import annotations

import logging
import socket
from datetime import datetime, timedelta, timezone

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from database import get_session
from modules.ipo.agent import config as cfg
from modules.ipo.agent.models import DrhpFiling
from modules.ipo.status_service import classify_doc, doc_parts, norm_name

logger = logging.getLogger(__name__)

# Two eligible DRHP rows for one company inside this window are the same
# filing listed twice (SEBI often lists the DRHP with and without its abridged
# prospectus link). Outside it, a new listing is a re-filing.
_SAME_FILING_DAYS = 45


def _now():
    return datetime.now(timezone.utc)


def worker_id() -> str:
    return f'{socket.gethostname()}:{id(object())}'


def company_key_for(company: str, doc_type: str | None = None) -> tuple[str, str]:
    """(key, clean company name) for a company_reports title."""
    name, _suffix, _messy = doc_parts(company, doc_type)
    return norm_name(name), name


def pipeline_match(db, company_key: str) -> dict | None:
    row = db.execute(text("""
        SELECT source_id, segment, company, industry, lead_manager, issue_size, sale_type,
               offer_type, exchange, drhp_filing_date, approval_date, ipo_url, first_seen
        FROM ipo.ipo_pipeline WHERE company_norm = :k
        ORDER BY (drhp_filing_date IS NULL) DESC, drhp_filing_date DESC NULLS LAST LIMIT 1
    """), {'k': company_key}).mappings().first()
    return dict(row) if row else None


def detect_new(db=None) -> dict:
    """Insert a drhp_filings row for every unseen DRHP-page document. Returns counts."""
    own = db is None
    db = db or get_session()
    counts = {'seen': 0, 'queued': 0, 'skipped': 0, 'duplicate': 0}
    try:
        rows = db.execute(text("""
            SELECT c.id, c.report_date, c.company, c.link, c.type
            FROM ipo.company_reports c
            LEFT JOIN ipo.drhp_filings f ON f.company_report_id = c.id
            WHERE c.type = 'DRHP' AND c.report_date >= :start AND f.id IS NULL
            ORDER BY c.id
        """), {'start': cfg.START_DATE}).mappings().all()
        for r in rows:
            counts['seen'] += 1
            kind = classify_doc(r['company'], r['link'], r['type'])
            key, name = company_key_for(r['company'], r['type'])
            f = DrhpFiling(
                company_report_id=r['id'], company_key=key or norm_name(r['company']),
                company_name=name or r['company'], report_date=r['report_date'],
                doc_kind=kind['kind'], doc_label=kind['label'],
                sebi_page_url=(r['link'] or '').strip() or None,
            )
            if kind['kind'] != 'drhp':
                f.eligible, f.status, f.skip_reason = False, 'skipped', f"document kind is {kind['label']}, not a DRHP"
            elif not f.sebi_page_url or not f.sebi_page_url.startswith('http'):
                f.eligible, f.status, f.skip_reason = False, 'skipped', 'no SEBI link on the row'
            else:
                earlier = (db.query(DrhpFiling)
                           .filter(DrhpFiling.company_key == f.company_key,
                                   DrhpFiling.eligible.is_(True),
                                   DrhpFiling.status != 'duplicate')
                           .order_by(DrhpFiling.report_date.desc()).first())
                if earlier and earlier.report_date and f.report_date and \
                        abs((f.report_date - earlier.report_date).days) <= _SAME_FILING_DAYS:
                    f.eligible, f.status = False, 'duplicate'
                    f.duplicate_of_filing_id = earlier.id
                    f.skip_reason = f'same filing as #{earlier.id} listed {earlier.report_date}'
                else:
                    f.eligible, f.status = True, 'queued'
                    p = pipeline_match(db, f.company_key)
                    if p:
                        f.pipeline_source_id, f.segment = p['source_id'], p['segment']
            try:
                with db.begin_nested():
                    db.add(f)
                    db.flush()
                counts[f.status if f.status in counts else 'skipped'] += 1
            except IntegrityError:
                logger.info(f'filing for company_report {r["id"]} already exists')
        db.commit()
    finally:
        if own:
            db.close()
    return counts


def recover_stale(db) -> int:
    cutoff = _now() - timedelta(hours=cfg.STALE_LEASE_HOURS)
    res = db.execute(text("""
        UPDATE ipo.drhp_filings SET status = 'failed', last_error = 'stale lease recovered',
               last_error_node = 'runner', locked_by = NULL, locked_at = NULL,
               next_attempt_at = now(), updated_at = now()
        WHERE status = 'processing' AND locked_at < :cutoff
    """), {'cutoff': cutoff})
    db.commit()
    return res.rowcount or 0


def due_filings(db, limit: int = 5) -> list[DrhpFiling]:
    now = _now()
    return (db.query(DrhpFiling)
            .filter(DrhpFiling.eligible.is_(True))
            .filter(((DrhpFiling.status == 'queued')) |
                    ((DrhpFiling.status == 'failed') & (DrhpFiling.attempts < cfg.MAX_ATTEMPTS) &
                     ((DrhpFiling.next_attempt_at.is_(None)) | (DrhpFiling.next_attempt_at <= now))))
            .order_by(DrhpFiling.report_date.asc(), DrhpFiling.id.asc())
            .limit(limit).all())


def claim(db, filing_id: int, worker: str) -> bool:
    """Atomically move a filing to 'processing'. False if someone else has it."""
    res = db.execute(text("""
        UPDATE ipo.drhp_filings
           SET status = 'processing', locked_by = :w, locked_at = now(),
               attempts = attempts + 1, last_error = NULL, last_error_node = NULL, updated_at = now()
         WHERE id = :id AND eligible AND status IN ('queued', 'failed')
     RETURNING id
    """), {'id': filing_id, 'w': worker})
    ok = res.first() is not None
    db.commit()
    return ok


def mark_generated(db, filing_id: int, thread_id: str) -> None:
    db.execute(text("""
        UPDATE ipo.drhp_filings SET status = 'generated', locked_by = NULL, locked_at = NULL,
               thread_id = :t, regen_of_two_pager_id = NULL, next_attempt_at = NULL, updated_at = now()
        WHERE id = :id
    """), {'id': filing_id, 't': thread_id})
    db.commit()


def mark_failed(db, filing_id: int, node: str, error: str, thread_id: str | None = None) -> None:
    db.execute(text("""
        UPDATE ipo.drhp_filings
           SET status = 'failed', locked_by = NULL, locked_at = NULL,
               last_error = :e, last_error_node = :n, thread_id = COALESCE(:t, thread_id),
               next_attempt_at = now() + make_interval(mins => :delay), updated_at = now()
         WHERE id = :id
    """), {'id': filing_id, 'e': (error or '')[:4000], 'n': node, 't': thread_id, 'delay': cfg.RETRY_DELAY_MIN})
    db.commit()


def mark_duplicate(db, filing_id: int, of_filing_id: int, sha: str) -> None:
    db.execute(text("""
        UPDATE ipo.drhp_filings SET status = 'duplicate', eligible = FALSE, locked_by = NULL, locked_at = NULL,
               duplicate_of_filing_id = :of, pdf_sha256 = :sha,
               skip_reason = 'identical PDF to filing #' || :of, updated_at = now()
        WHERE id = :id
    """), {'id': filing_id, 'of': of_filing_id, 'sha': sha})
    db.commit()


def requeue_for_regeneration(db, filing_id: int, two_pager_id: int) -> None:
    db.execute(text("""
        UPDATE ipo.drhp_filings SET status = 'queued', eligible = TRUE, attempts = 0,
               regen_of_two_pager_id = :tp, next_attempt_at = NULL, last_error = NULL,
               last_error_node = NULL, updated_at = now()
        WHERE id = :id
    """), {'id': filing_id, 'tp': two_pager_id})
    db.commit()


def requeue_manual(db, filing_id: int) -> None:
    db.execute(text("""
        UPDATE ipo.drhp_filings SET status = 'queued', eligible = TRUE, attempts = 0,
               next_attempt_at = NULL, last_error = NULL, last_error_node = NULL,
               locked_by = NULL, locked_at = NULL, updated_at = now()
        WHERE id = :id AND status IN ('failed', 'generated', 'queued', 'skipped', 'processing')
    """), {'id': filing_id})
    db.commit()
