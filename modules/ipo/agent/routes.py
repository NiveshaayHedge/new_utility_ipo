"""Flask blueprint `ipo_agent` under /ipo/agent.

Deliberately small: three JSON endpoints (list, detail, review) behind the
Two-Pager column on the All IPOs and IPO Status tabs. Reading needs IPO access; Approve/Reject needs admin
(same rule as the IPO Admin Panel). Operational actions (scan, retry) are
CLI-only: `python -m modules.ipo.agent.cli`."""
from __future__ import annotations

import logging
import re
from functools import wraps

from flask import Blueprint, Response, jsonify, request, session, url_for

from database import get_session
from modules.auth.decorators import access_required
from modules.ipo import s3 as ipo_s3
from modules.ipo.agent import config as cfg, feedback, repository
from modules.ipo.agent.models import TwoPager
from modules.ipo.agent.schemas import SECTION_LABELS

logger = logging.getLogger(__name__)
bp = Blueprint('ipo_agent', __name__, url_prefix='/ipo/agent')


def _is_admin() -> bool:
    return bool(session.get('user_is_admin')) or (session.get('user_role') or '').lower() == 'admin'


def admin_required(f):
    @wraps(f)
    def w(*a, **kw):
        if not _is_admin():
            return jsonify({'error': 'Admin access required'}), 403
        return f(*a, **kw)
    return w


def _app_url(two_pager_id: int, kind: str, version: int | None):
    """App-served file link (access-controlled, never expires, cache-busted by version)."""
    return url_for('ipo_agent.api_file', two_pager_id=two_pager_id, kind=kind, v=version or 1)


@bp.route('/api/two-pagers')
@access_required('ipo')
def api_list():
    db = get_session()
    try:
        return jsonify({'data': repository.list_two_pagers(db, request.args.get('status') or None)})
    finally:
        db.close()


@bp.route('/api/two-pagers/<int:two_pager_id>')
@access_required('ipo')
def api_detail(two_pager_id):
    db = get_session()
    try:
        d = repository.two_pager_detail(db, two_pager_id)
    finally:
        db.close()
    if d is None:
        return jsonify({'error': 'not found'}), 404
    d['pdf_url'] = _app_url(two_pager_id, 'pdf', d.get('version'))
    d['md_url'] = _app_url(two_pager_id, 'md', d.get('version'))
    d['can_review'] = _is_admin()
    d['review_tags'] = cfg.REVIEW_TAGS
    d['section_labels'] = SECTION_LABELS
    return jsonify(d)


@bp.route('/api/two-pagers/<int:two_pager_id>/file/<kind>')
@access_required('ipo')
def api_file(two_pager_id, kind):
    """Stream the stored brief (pdf | md) from S3 through the app."""
    if kind not in ('pdf', 'md'):
        return jsonify({'error': 'kind must be pdf or md'}), 400
    db = get_session()
    try:
        tp = db.get(TwoPager, two_pager_id)
        if tp is None:
            return jsonify({'error': 'not found'}), 404
        url, name = (tp.s3_pdf_url, tp.company_name) if kind == 'pdf' else (tp.s3_md_url, tp.company_name)
        version = tp.version
    finally:
        db.close()
    data = ipo_s3.download_bytes(url) if url else None
    if not data:
        return jsonify({'error': 'file not available in storage'}), 404
    safe = re.sub(r'[^A-Za-z0-9]+', '_', name or 'brief').strip('_')[:60]
    mime = 'application/pdf' if kind == 'pdf' else 'text/markdown; charset=utf-8'
    disposition = 'inline' if kind == 'pdf' else 'attachment'
    resp = Response(data, mimetype=mime)
    resp.headers['Content-Disposition'] = f'{disposition}; filename="{safe}_two_pager_v{version}.{kind}"'
    resp.headers['Cache-Control'] = 'no-store'
    return resp


@bp.route('/api/two-pagers/<int:two_pager_id>/review', methods=['POST'])
@access_required('ipo')
@admin_required
def api_review(two_pager_id):
    payload = request.get_json(silent=True) or {}
    try:
        out = feedback.submit_review(two_pager_id, session.get('user_email'), session.get('user_name'), payload)
    except feedback.ReviewError as e:
        return jsonify({'error': str(e)}), 400
    except Exception as e:  # noqa: BLE001
        logger.error(f'review failed: {e}', exc_info=True)
        return jsonify({'error': 'Failed to save review'}), 500
    return jsonify(out)
