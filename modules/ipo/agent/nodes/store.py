"""store: upload the brief to S3 (versioned key) and write the two_pagers row."""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone

from sqlalchemy import text

from database import get_session
from modules.ipo import s3 as ipo_s3
from modules.ipo.agent import config as cfg, prompts
from modules.ipo.agent.models import TwoPager


def store(state: dict) -> dict:
    t0 = time.time()
    filing = state['filing']
    fid = filing['id']
    key_base = f"{cfg.S3_PREFIX_REPORTS}/{filing['company_key']}/{fid}"
    analysis = state.get('analysis') or {}
    sc = analysis.get('screen') or {}
    brief_json = {'brief': state['brief'], 'screen': sc, 'findings': analysis.get('findings'),
                  'sources': (state.get('research') or {}).get('sources'), 'sections': state.get('sections'),
                  'company': state['company'], 'derived_fields': state['brief'].get('derived_fields')}
    trace = state.get('trace') or []
    totals = {'input_tokens': sum(t.get('input_tokens', 0) for t in trace),
              'output_tokens': sum(t.get('output_tokens', 0) for t in trace),
              'llm_calls': sum(t.get('calls', 1 if t.get('model') else 0) for t in trace),
              'ms': sum(t.get('ms', 0) for t in trace)}
    mem = state.get('memory') or {}
    methodology = {
        'prompt_version': prompts.PROMPT_VERSION, 'models': {'pro': cfg.PRO_MODEL, 'fast': cfg.FAST_MODEL},
        'industry': mem.get('industry') or (state['company'].get('pipeline') or {}).get('industry'),
        'lessons_applied': sorted(set((mem.get('lesson_ids') or []))),
        'lessons_by_node': {'plan': (state.get('plan') or {}).get('lesson_ids'),
                            'analyse': analysis.get('lesson_ids'),
                            'compose': (state.get('brief') or {}).get('lesson_ids'),
                            'quality': (state.get('quality') or {}).get('lesson_ids')},
        'exemplars': mem.get('exemplar_ids'), 'prior_reviews_seen': [r.get('review_id') for r in mem.get('prior_reviews') or []],
        'research': {'queries': (state.get('research') or {}).get('queries'), 'plan': state.get('plan')},
        'pdf': {k: v for k, v in (state.get('pdf') or {}).items() if k in ('sha256', 'bytes', 'pages', 'pdf_url', 'dap_url', 's3_url')},
        'sections_found': sorted((state.get('sections') or {}).keys()),
        'usage': totals, 'trace': trace, 'warnings': state.get('warnings'),
        'regen_of': (state.get('regen') or {}).get('two_pager_id'), 'triggered_by': state.get('triggered_by'),
    }

    db = get_session()
    try:
        version = (db.execute(text('SELECT COALESCE(MAX(version), 0) + 1 FROM ipo.two_pagers WHERE filing_id = :f'),
                              {'f': fid}).scalar() or 1)
        prefix = f'{key_base}/v{version}'
        with open(state['render']['pdf_path'], 'rb') as f:
            pdf_url = ipo_s3.upload_bytes(f'{prefix}/brief.pdf', f.read(), 'application/pdf')
        json_url = ipo_s3.upload_bytes(f'{prefix}/brief.json',
                                       json.dumps({'brief': brief_json, 'methodology': methodology},
                                                  ensure_ascii=False, default=str).encode('utf-8'),
                                       'application/json')
        with open(state['render']['md_path'], 'rb') as f:
            md_url = ipo_s3.upload_bytes(f'{prefix}/brief.md', f.read(), 'text/markdown')

        regen = state.get('regen') or {}
        tp = TwoPager(
            filing_id=fid, version=version, status='pending_review',
            company_key=filing['company_key'], company_name=state['company'].get('name') or filing['company_name'],
            s3_pdf_url=pdf_url, s3_json_url=json_url, s3_md_url=md_url, brief_json=brief_json,
            moat_verdict=sc.get('moat_verdict'), action_verdict=sc.get('action_verdict'), confidence=sc.get('confidence'),
            methodology_json=methodology, quality_json={k: v for k, v in (state.get('quality') or {}).items() if k != 'previous_brief'},
            page_count=state['render'].get('page_count'), parent_two_pager_id=regen.get('two_pager_id'),
            regen_reason=(regen.get('review') or {}).get('overall_feedback') if regen else None,
            thread_id=state.get('thread_id'), generated_at=datetime.now(timezone.utc), generation_ms=totals['ms'],
        )
        db.add(tp)
        db.flush()
        db.execute(text("""
            UPDATE ipo.two_pagers SET status = 'superseded'
            WHERE filing_id = :f AND id <> :id AND status IN ('pending_review', 'rejected', 'regeneration_required')
        """), {'f': fid, 'id': tp.id})
        db.commit()
        stored = {'two_pager_id': tp.id, 'version': version, 's3_pdf_url': pdf_url, 's3_json_url': json_url, 's3_md_url': md_url}
    finally:
        db.close()
    # memory bookkeeping: which lessons this brief used, and what the company is (for exemplar matching)
    from modules.ipo.agent import memory as _memory
    _memory.record_applied(stored['two_pager_id'], methodology['lessons_applied'], mem.get('query_text'))
    return {'stored': stored, '_usage': [{'step': 'store', 'ms': int((time.time() - t0) * 1000)}]}
