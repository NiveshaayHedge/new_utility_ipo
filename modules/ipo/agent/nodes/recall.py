"""recall: pull lessons, exemplars and earlier reviews for this company."""
from __future__ import annotations

import time

from database import get_session
from modules.ipo.agent import memory


def recall(state: dict) -> dict:
    t0 = time.time()
    company = state['company']
    industry = (company.get('pipeline') or {}).get('industry') or (state.get('extracts', {}).get('business') or {}).get('industry')
    b = (state.get('extracts') or {}).get('business') or {}
    query_text = ' '.join(x for x in [b.get('one_line') or company.get('name') or '', industry or '',
                                      b.get('focus_sector_match') or '', (b.get('what_it_does') or '')[:400]] if x)
    db = get_session()
    try:
        mem = memory.recall(db, company['key'], industry, query_text=query_text)
    finally:
        db.close()
    mem['industry'] = industry
    mem['query_text'] = query_text
    return {'memory': mem, '_usage': [{'step': 'recall', 'ms': int((time.time() - t0) * 1000)}]}
