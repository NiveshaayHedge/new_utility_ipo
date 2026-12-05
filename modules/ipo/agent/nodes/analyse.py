"""analyse: run the 13 tests and produce the two verdicts."""
from __future__ import annotations

import json
import time

from modules.ipo.agent import config as cfg, llm, memory, prompts
from modules.ipo.agent.schemas import Analysis


def analyse(state: dict) -> dict:
    t0 = time.time()
    mem = state.get('memory') or {}
    lessons = memory.lessons_for(mem, ('verdict_calibration', 'research_check'))
    payload = {
        'company': {'name': state['company'].get('name'), 'drhp_listed': state['company'].get('report_date'),
                    'pipeline_facts': state['company'].get('pipeline'), 'earlier_filings': state['company'].get('earlier_filings')},
        'extracts': state.get('extracts'),
        'external_research': state.get('research'),
        'research_plan_extra_checks': (state.get('plan') or {}).get('extra_checks'),
        'regeneration_feedback': (state.get('regen') or {}).get('review'),
        'today': time.strftime('%Y-%m-%d'),
    }
    user = json.dumps(payload, ensure_ascii=False, default=str)
    if lessons:
        user += '\n\n' + prompts.lessons_block(lessons)
    pb = prompts.profile_block(mem.get('profile'))
    if pb:
        user += '\n\n' + pb
    obj, usage = llm.structured(llm.pro(), Analysis, prompts.SYSTEM_ANALYSE, user)
    a = obj.model_dump()
    warnings = list(state.get('warnings') or [])
    sc = a['screen']
    # Rule 6, enforced mechanically: unproven is not disproven.
    if not sc.get('share_established') and sc.get('moat_verdict') == 'Low':
        low_evidence = any(w in (sc.get('moat_reason') or '').lower()
                           for w in ('commodity', 'price-taker', 'price taker', 'undifferentiated', 'tender'))
        if not low_evidence:
            sc['moat_verdict'] = 'Unclear'
            sc['moat_reason'] = (sc.get('moat_reason') or '') + ' [Set to Unclear: share position not established and no evidence of a commodity position.]'
            warnings.append('moat verdict Low overridden to Unclear (rule 6)')
    a['lesson_ids'] = [l['id'] for l in lessons]
    return {'analysis': a, 'warnings': warnings,
            '_usage': [dict(usage, step='analyse', ms=int((time.time() - t0) * 1000), model=cfg.PRO_MODEL)]}
