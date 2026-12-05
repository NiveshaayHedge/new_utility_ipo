"""IPO data access layer.

Reads/writes `ipo.company_reports` and reads `universal.users` for analyst
lookups. All operations are synchronous (psycopg2 via SQLAlchemy) — the
original FastAPI app used async asyncpg, but the rest of this dashboard is
Flask sync so we keep the stack consistent.
"""
from datetime import datetime, date
from sqlalchemy import text

from database import get_session


def _format_report_row(row):
    """Normalise a DB row dict for the frontend (JS expects these keys)."""
    d = dict(row)
    for k, v in list(d.items()):
        if v == 'NULL' or v is None:
            d[k] = ''
    if isinstance(d.get('report_date'), (datetime, date)):
        d['date'] = d['report_date'].strftime('%Y-%m-%d')
    else:
        d['date'] = str(d.get('report_date') or '')

    raw_status = d.get('ipo_released_status')
    is_released = False
    if raw_status and str(raw_status).lower() not in ('false', '0', 'no', 'off', ''):
        is_released = True

    return {
        'date': d.get('date', ''),
        'company_name': d.get('company', ''),
        'ipo_type': d.get('type', ''),
        'source_link': d.get('link', ''),
        'research_pdf': d.get('research_pdf', ''),
        'analyst_name': d.get('analyst', ''),
        'analyst_decision': d.get('analyst_decision', ''),
        'analyst_view': d.get('analyst_view', ''),
        'admin_decision': d.get('admin_decision', ''),
        'admin_comment': d.get('admin_comment', ''),
        'ipo_released_status': is_released,
        'ipo_released': is_released,
        'company': d.get('company', ''),
        'type': d.get('type', ''),
        'link': d.get('link', ''),
        'analyst': d.get('analyst', ''),
    }


def _two_pager_ids_by_company():
    """company key -> latest two-pager id from the IPO agent (empty if disabled)."""
    try:
        from modules.ipo.agent import config as agent_cfg
        if not agent_cfg.ENABLED:
            return {}
        from modules.ipo.agent.repository import latest_by_company
        return {k: {'id': v['two_pager_id'], 'action_verdict': v.get('action_verdict')}
                for k, v in latest_by_company().items() if v.get('two_pager_id')}
    except Exception as e:  # noqa: BLE001
        import logging
        logging.getLogger(__name__).warning(f'two-pager lookup skipped: {e}')
        return {}


def reload_data():
    """All company reports (sorted DESC by date), formatted for the frontend.
    Each row carries `two_pager_id` when the IPO agent has a brief for that company."""
    db = get_session()
    try:
        rows = db.execute(text("""
            SELECT report_date, company, type, link, research_pdf,
                   analyst, analyst_decision, analyst_view, admin_decision,
                   admin_comment, ipo_released_status
            FROM ipo.company_reports
            WHERE type IS DISTINCT FROM 'RHP'  -- RHP rows stay in the DB, off the dashboard
            ORDER BY report_date DESC NULLS LAST
        """)).mappings().all()
        out = [_format_report_row(r) for r in rows]
        tp_by_key = _two_pager_ids_by_company()
        if tp_by_key:
            from modules.ipo.status_service import doc_parts, norm_name
            for row, r in zip(out, rows):
                name, _suffix, _messy = doc_parts(r['company'], r['type'])
                tp = tp_by_key.get(norm_name(name))
                row['two_pager_id'] = tp['id'] if tp else None
                row['agent_verdict'] = tp['action_verdict'] if tp else None
        else:
            for row in out:
                row['two_pager_id'] = None
                row['agent_verdict'] = None
        return out
    finally:
        db.close()


def get_user_info(email):
    """Look up username + role + admin status by email from universal.users."""
    db = get_session()
    try:
        row = db.execute(text("""
            SELECT username, email, role, is_admin
            FROM universal.users
            WHERE email = :email
        """), {'email': email}).mappings().first()
        if row:
            return {'username': row['username'], 'role': row['role'], 'is_admin': row['is_admin']}
        return None
    finally:
        db.close()


def list_users():
    """All users (for the analyst-assignment dropdown)."""
    db = get_session()
    try:
        rows = db.execute(text("""
            SELECT username, email, role
            FROM universal.users
            ORDER BY username ASC
        """)).mappings().all()
        return [{'username': r['username'], 'email': r['email'], 'role': r['role']} for r in rows]
    finally:
        db.close()


def get_user_email_by_name(username):
    db = get_session()
    try:
        row = db.execute(text("""
            SELECT email FROM universal.users WHERE username = :u
        """), {'u': username}).mappings().first()
        return row['email'] if row else None
    finally:
        db.close()


def admin_update_report(company, analyst, admin_decision, admin_comment, ipo_released_status):
    """Admin: assign analyst, set decision/comment/released."""
    db = get_session()
    try:
        db.execute(text("""
            UPDATE ipo.company_reports
            SET analyst = :analyst,
                admin_decision = :admin_decision,
                admin_comment = :admin_comment,
                ipo_released_status = :ipo_released_status
            WHERE company = :company
        """), {
            'analyst': analyst,
            'admin_decision': admin_decision,
            'admin_comment': admin_comment,
            'ipo_released_status': 'true' if ipo_released_status else 'false',
            'company': company,
        })
        db.commit()
    finally:
        db.close()


def mywork_update(company, username, analyst_decision, analyst_view, research_pdf_url=None):
    """Analyst: update their own decision/view/research PDF for an assigned company."""
    db = get_session()
    try:
        db.execute(text("""
            UPDATE ipo.company_reports
            SET analyst_decision = :analyst_decision,
                research_pdf = COALESCE(:research_pdf, research_pdf),
                analyst_view = :analyst_view
            WHERE company = :company AND analyst = :analyst
        """), {
            'analyst_decision': analyst_decision,
            'research_pdf': research_pdf_url,
            'analyst_view': analyst_view,
            'company': company,
            'analyst': username,
        })
        db.commit()

        row = db.execute(text("""
            SELECT report_date, company, type, research_pdf, analyst_decision, analyst_view
            FROM ipo.company_reports
            WHERE company = :company AND analyst = :analyst
        """), {'company': company, 'analyst': username}).mappings().first()
        if not row:
            return None
        rd = row['report_date']
        return {
            'date': rd.strftime('%Y-%m-%d') if hasattr(rd, 'strftime') else str(rd or ''),
            'company_name': row['company'],
            'ipo_type': row['type'],
            'research_pdf': row['research_pdf'],
            'analyst_decision': row['analyst_decision'],
            'analyst_view': row['analyst_view'],
        }
    finally:
        db.close()


def mywork_entries(username):
    """All company reports assigned to a specific analyst."""
    db = get_session()
    try:
        rows = db.execute(text("""
            SELECT report_date, company, type, link, research_pdf,
                   analyst, analyst_decision, admin_decision, admin_comment,
                   ipo_released_status, analyst_view
            FROM ipo.company_reports
            WHERE analyst = :u AND type IS DISTINCT FROM 'RHP'
            ORDER BY report_date DESC
        """), {'u': username}).mappings().all()
        tp_by_key = _two_pager_ids_by_company()
        from modules.ipo.status_service import doc_parts, norm_name
        out = []
        for r in rows:
            rd = r['report_date']
            name, _suffix, _messy = doc_parts(r['company'], r['type'])
            tp = tp_by_key.get(norm_name(name)) if tp_by_key else None
            out.append({
                'two_pager_id': tp['id'] if tp else None,
                'agent_verdict': tp['action_verdict'] if tp else None,
                'date': rd.strftime('%Y-%m-%d') if hasattr(rd, 'strftime') else str(rd or ''),
                'company_name': r['company'],
                'ipo_type': r['type'],
                'source_link': r['link'],
                'research_pdf': r['research_pdf'],
                'analyst': r['analyst'],
                'analyst_decision': r['analyst_decision'],
                'admin_decision': r['admin_decision'],
                'admin_comment': r['admin_comment'],
                'decision': r['analyst_decision'],
                'ipo_released': bool(r['ipo_released_status']) and str(r['ipo_released_status']).lower() not in ('false', '0', '', 'no'),
                'analyst_view': r['analyst_view'],
            })
        return out
    finally:
        db.close()


def insert_sebi_rows(rows):
    """Bulk insert SEBI-approved companies (admin CSV upload).

    `rows` is a list of tuples (report_date, company, link, type, analyst,
    research_pdf, admin_decision, admin_comment). Duplicates (same date+company)
    are skipped via the unique constraint.
    """
    if not rows:
        return 0
    db = get_session()
    try:
        for r in rows:
            db.execute(text("""
                INSERT INTO ipo.company_reports
                    (report_date, company, link, type, analyst, research_pdf, admin_decision, admin_comment)
                VALUES (:report_date, :company, :link, :type, :analyst, :research_pdf, :admin_decision, :admin_comment)
                ON CONFLICT (report_date, company) DO NOTHING
            """), {
                'report_date': r[0], 'company': r[1], 'link': r[2], 'type': r[3],
                'analyst': r[4], 'research_pdf': r[5], 'admin_decision': r[6], 'admin_comment': r[7],
            })
        db.commit()
        return len(rows)
    finally:
        db.close()
