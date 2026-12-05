"""plan: decide the external lookups and the filing-specific checks."""
from __future__ import annotations

import json
import time

from modules.ipo.agent import config as cfg, llm, memory, prompts
from modules.ipo.agent.schemas import ResearchPlan


def _compact(extracts: dict) -> dict:
    b = extracts.get('business') or {}
    f = extracts.get('financials') or {}
    m = extracts.get('market') or {}
    c = extracts.get('customers') or {}
    return {
        'legal_name': b.get('legal_name'), 'one_line': b.get('one_line'), 'industry': b.get('industry'),
        'what_it_does': (b.get('what_it_does') or '')[:600], 'focus_sector_match': b.get('focus_sector_match'),
        'peers_in_drhp': [p.get('name') for p in (f.get('peers') or [])][:6],
        'margin_moves': f.get('margin_moves'), 'one_offs': (f.get('one_offs_and_accounting') or '')[:600],
        'claims': [(x.get('claim'), x.get('exact_scope'), x.get('source'), x.get('commissioned_by_issuer'))
                   for x in (m.get('claims') or [])][:6],
        'industry_report_author': m.get('industry_report_author'),
        'competitors_named': [x.get('name') for x in (m.get('competitors') or [])][:6],
        'concentration': {'years': c.get('years'), 'largest': c.get('largest_pct'), 'top5': c.get('top5_pct'),
                          'top10': c.get('top10_pct')},
        'ratings_in_drhp': (extracts.get('governance') or {}).get('ratings_in_drhp'),
    }


def plan(state: dict) -> dict:
    t0 = time.time()
    mem = state.get('memory') or {}
    lessons = memory.lessons_for(mem, ('research_check',))
    regen = state.get('regen')
    user = json.dumps({'extract_summary': _compact(state.get('extracts') or {}),
                       'pipeline_facts': (state['company'].get('pipeline') or {}),
                       'regeneration_feedback': (regen or {}).get('review'),
                       'prior_reviews': mem.get('prior_reviews')}, ensure_ascii=False, default=str)
    if lessons:
        user += '\n\n' + prompts.lessons_block(lessons, 'RESEARCH CHECKS LEARNED FROM REVIEWERS (include as extra_checks)')
    pb = prompts.profile_block(mem.get('profile'))
    if pb:
        user += '\n\n' + pb
    obj, usage = llm.structured(llm.pro(temperature=0.1), ResearchPlan, prompts.SYSTEM_PLAN, user)
    p = obj.model_dump()
    p['peer_names'] = p.get('peer_names', [])[:4]
    p['lesson_ids'] = [l['id'] for l in lessons]
    return {'plan': p, '_usage': [dict(usage, step='plan', ms=int((time.time() - t0) * 1000), model=cfg.PRO_MODEL)]}
