"""render: brief JSON -> two-page PDF + markdown; flag when it runs long."""
from __future__ import annotations

import os
import time

import pypdfium2 as pdfium

from modules.ipo.agent import config as cfg, render


def render_node(state: dict) -> dict:
    t0 = time.time()
    fid = state['filing']['id']
    base = os.path.join(cfg.CACHE_DIR, 'filings', str(fid))
    os.makedirs(base, exist_ok=True)
    meta = render.meta_from_state(state)
    md = render.build_markdown(state['brief'], state['analysis'], meta)
    pdf_path, md_path = os.path.join(base, 'brief.pdf'), os.path.join(base, 'brief.md')
    # Try normal type first; if it spills past two pages, shrink text before asking the LLM to cut.
    compact_used = 1.0
    for factor in (1.0, 0.94, 0.89):
        pdf_bytes = render.build_pdf(state['brief'], state['analysis'], meta, compact=factor)
        with open(pdf_path, 'wb') as f:
            f.write(pdf_bytes)
        page_count = len(pdfium.PdfDocument(pdf_path))
        compact_used = factor
        if page_count <= 2:
            break
    with open(md_path, 'w', encoding='utf-8') as f:
        f.write(md)
    r = dict(state.get('render') or {})
    tighten = int(r.get('tighten', 0))
    needs = page_count > 2 and tighten < cfg.MAX_TIGHTEN_PASSES
    r.update({'pdf_path': pdf_path, 'md_path': md_path, 'page_count': page_count, 'needs_tighten': needs,
              'tighten': tighten, 'tighten_pct': 15 + 15 * max(0, page_count - 2), 'from_tighten': False,
              'compact': compact_used})
    warnings = list(state.get('warnings') or [])
    if page_count > 2 and not needs:
        warnings.append(f'brief rendered to {page_count} pages after tightening')
    return {'render': r, 'warnings': warnings, '_usage': [{'step': 'render', 'ms': int((time.time() - t0) * 1000)}]}
