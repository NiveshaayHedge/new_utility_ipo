"""SEBI document access: resolve a listing page to its PDF(s) and download
them robustly. SEBI drops long connections part-way, so downloads resume
with HTTP Range until the declared length is reached."""
from __future__ import annotations

import hashlib
import html
import logging
import os
import re
import time
from urllib.parse import urljoin, unquote

import httpx

from modules.ipo.agent import config as cfg

logger = logging.getLogger(__name__)

_ATTACH_RE = re.compile(r'(?:https?://www\.sebi\.gov\.in)?/?sebi_data/attachdocs/[^"\'\s<>]+?\.pdf', re.I)
_COMMON_RE = re.compile(r'(?:https?://www\.sebi\.gov\.in)?/?sebi_data/commondocs/[^"\'\s<>]+?\.pdf', re.I)
_TITLE_RE = re.compile(r'<title>\s*(?:SEBI\s*\|\s*)?([^<]+)</title>', re.I)


def _abs(u: str) -> str:
    u = html.unescape(u.strip())
    if u.startswith('http'):
        return u
    return urljoin('https://www.sebi.gov.in/', u.lstrip('/'))


def resolve_document(page_url: str) -> dict:
    """Return {'pdf_url', 'dap_url', 'title', 'page_url'} for a SEBI listing link.

    If the link is itself a PDF, it is the pdf_url. The main filing is the
    attachdocs PDF (embedded in the page's viewer iframe); the Draft Abridged
    Prospectus, when present, is the commondocs PDF."""
    if not page_url:
        raise ValueError('empty SEBI link')
    if page_url.lower().endswith('.pdf'):
        return {'pdf_url': page_url, 'dap_url': None, 'title': '', 'page_url': page_url}
    with httpx.Client(headers=cfg.SEBI_HEADERS, verify=False, follow_redirects=True, timeout=60) as c:
        r = c.get(page_url)
        r.raise_for_status()
        body = r.text
    attach = [_abs(m) for m in _ATTACH_RE.findall(body)]
    common = [_abs(m) for m in _COMMON_RE.findall(body)]
    # Prefer the iframe target if present (that is the document being listed).
    m = re.search(r'\?file=([^\'"&\s]+\.pdf)', body, re.I)
    pdf_url = _abs(unquote(m.group(1))) if m else (attach[0] if attach else None)
    if not pdf_url and common:
        pdf_url = common[0]
        common = common[1:]
    dap = next((u for u in common if re.search(r'abridged|dap', unquote(u), re.I)), (common[0] if common else None))
    title = ''
    tm = _TITLE_RE.search(body)
    if tm:
        title = re.sub(r'\s+', ' ', html.unescape(tm.group(1))).strip()
    if not pdf_url:
        raise RuntimeError(f'no PDF found on SEBI page {page_url}')
    return {'pdf_url': pdf_url, 'dap_url': dap, 'title': title, 'page_url': page_url}


def download(url: str, dest: str, attempts: int | None = None) -> dict:
    """Download `url` to `dest` with Range-based resume. Returns {'bytes','sha256'}."""
    attempts = attempts or cfg.DOWNLOAD_ATTEMPTS
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    part = dest + '.part'
    expected = None
    last_err = None
    with httpx.Client(headers=cfg.SEBI_HEADERS, verify=False, follow_redirects=True,
                      timeout=httpx.Timeout(cfg.DOWNLOAD_TIMEOUT_S, connect=30)) as c:
        try:
            h = c.head(url)
            if h.status_code == 200 and h.headers.get('content-length'):
                expected = int(h.headers['content-length'])
        except Exception as e:  # noqa: BLE001
            logger.info(f'HEAD failed for {url}: {e}')
        for attempt in range(1, attempts + 1):
            have = os.path.getsize(part) if os.path.exists(part) else 0
            if expected is not None and have >= expected:
                break
            headers = {'Range': f'bytes={have}-'} if have else {}
            try:
                with c.stream('GET', url, headers=headers) as r:
                    if r.status_code == 200 and have:
                        # server ignored Range; start over
                        have = 0
                        mode = 'wb'
                    elif r.status_code in (200, 206):
                        mode = 'ab' if have else 'wb'
                    else:
                        r.raise_for_status()
                        mode = 'wb'
                    if expected is None:
                        cr = r.headers.get('content-range')
                        if cr and '/' in cr:
                            expected = int(cr.rsplit('/', 1)[1])
                        elif r.headers.get('content-length') and not have:
                            expected = int(r.headers['content-length'])
                    with open(part, mode) as f:
                        for chunk in r.iter_bytes(1 << 16):
                            f.write(chunk)
                have = os.path.getsize(part)
                if expected is None or have >= expected:
                    break
                logger.info(f'partial download {have}/{expected} for {url}; resuming (attempt {attempt})')
            except Exception as e:  # noqa: BLE001
                last_err = e
                logger.warning(f'download attempt {attempt} failed for {url}: {e}')
                time.sleep(min(30, 3 * attempt))
    have = os.path.getsize(part) if os.path.exists(part) else 0
    if not have or (expected is not None and have < expected):
        raise RuntimeError(f'download incomplete for {url}: {have}/{expected} bytes ({last_err})')
    with open(part, 'rb') as f:
        head = f.read(5)
    if not head.startswith(b'%PDF'):
        raise RuntimeError(f'downloaded file is not a PDF: {url}')
    os.replace(part, dest)
    sha = hashlib.sha256()
    with open(dest, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            sha.update(chunk)
    return {'bytes': have, 'sha256': sha.hexdigest()}
