"""fetch: resolve the SEBI listing page, download the DRHP (and the abridged
prospectus when present), extract page text, detect identical re-listings."""
from __future__ import annotations

import logging
import os
import time

from sqlalchemy import text

from database import get_session
from modules.ipo import s3 as ipo_s3
from modules.ipo.agent import config as cfg, pdfx, sebi

logger = logging.getLogger(__name__)


def fetch(state: dict) -> dict:
    t0 = time.time()
    filing = state['filing']
    fid = filing['id']
    base = os.path.join(cfg.CACHE_DIR, 'filings', str(fid))
    os.makedirs(base, exist_ok=True)

    doc = sebi.resolve_document(filing['sebi_page_url'])
    pdf_path = os.path.join(base, 'drhp.pdf')
    if not os.path.exists(pdf_path):
        info = sebi.download(doc['pdf_url'], pdf_path)
    else:
        import hashlib
        h = hashlib.sha256()
        with open(pdf_path, 'rb') as f:
            for chunk in iter(lambda: f.read(1 << 20), b''):
                h.update(chunk)
        info = {'bytes': os.path.getsize(pdf_path), 'sha256': h.hexdigest()}

    dap_path = None
    if doc.get('dap_url'):
        try:
            dap_path = os.path.join(base, 'dap.pdf')
            if not os.path.exists(dap_path):
                sebi.download(doc['dap_url'], dap_path, attempts=3)
        except Exception as e:  # noqa: BLE001
            logger.info(f'DAP download skipped for filing {fid}: {e}')
            dap_path = None

    pages = pdfx.extract_pages(pdf_path)
    pages_path = os.path.join(base, 'pages.json')
    pdfx.save_pages(pages, pages_path)
    dap_pages_path = None
    if dap_path:
        try:
            pdfx.save_pages(pdfx.extract_pages(dap_path), os.path.join(base, 'dap_pages.json'))
            dap_pages_path = os.path.join(base, 'dap_pages.json')
        except Exception as e:  # noqa: BLE001
            logger.info(f'DAP text extraction failed: {e}')

    db = get_session()
    duplicate_of = None
    pdf_s3_url = None
    try:
        dup = db.execute(text("""
            SELECT id FROM ipo.drhp_filings
            WHERE pdf_sha256 = :sha AND id <> :id AND status IN ('generated', 'processing', 'queued')
            ORDER BY id LIMIT 1
        """), {'sha': info['sha256'], 'id': fid}).first()
        if dup and not state.get('regen'):
            duplicate_of = dup[0]
        # cache the raw PDF in S3 once per hash (best effort)
        try:
            key = f"{cfg.S3_PREFIX_SOURCE}/{info['sha256']}.pdf"
            if not ipo_s3.object_exists(key) and info['bytes'] <= 80 * 1024 * 1024:
                with open(pdf_path, 'rb') as f:
                    pdf_s3_url = ipo_s3.upload_bytes(key, f.read(), 'application/pdf')
            else:
                pdf_s3_url = ipo_s3.url_for_key(key)
        except Exception as e:  # noqa: BLE001
            logger.warning(f'raw PDF S3 cache failed: {e}')
        db.execute(text("""
            UPDATE ipo.drhp_filings SET pdf_url = :pdf_url, dap_url = :dap_url, pdf_sha256 = :sha,
                   pdf_pages = :pages, pdf_bytes = :bytes, pdf_s3_url = COALESCE(:s3, pdf_s3_url), updated_at = now()
            WHERE id = :id
        """), {'pdf_url': doc['pdf_url'], 'dap_url': doc.get('dap_url'), 'sha': info['sha256'],
               'pages': len(pages), 'bytes': info['bytes'], 's3': pdf_s3_url, 'id': fid})
        db.commit()
    finally:
        db.close()

    return {
        'pdf': {'path': pdf_path, 'pages_path': pages_path, 'dap_pages_path': dap_pages_path,
                'sha256': info['sha256'], 'bytes': info['bytes'], 'pages': len(pages),
                'pdf_url': doc['pdf_url'], 'dap_url': doc.get('dap_url'), 'title': doc.get('title'),
                'duplicate_of': duplicate_of, 's3_url': pdf_s3_url},
        '_usage': [{'step': 'fetch', 'ms': int((time.time() - t0) * 1000)}],
    }
