"""compose: write the 17 sections (two structured calls). Also handles the
revision pass (quality issues) and the tighten pass (over two pages)."""
from __future__ import annotations

import json
import time

from modules.ipo.agent import config as cfg, llm, memory, prompts
from modules.ipo.agent.schemas import BriefPage1, BriefPage2

_P1_KEYS = tuple(f's{i:02d}' for i in range(1, 9))
_P2_KEYS = tuple(f's{i:02d}' for i in range(9, 18))


def _inputs(state: dict) -> dict:
    return {
        'company': {'name': state['company'].get('name'), 'drhp_listed': state['company'].get('report_date'),
                    'pipeline_facts': state['company'].get('pipeline')},
        'extracts': state.get('extracts'),
        'external_research': state.get('research'),
        'analysis': state.get('analysis'),
        'sections_located': state.get('sections'),
    }


def _guidance(state: dict, section_keys: tuple[str, ...]) -> str:
    mem = state.get('memory') or {}
    parts = []
    pb = prompts.profile_block(mem.get('profile'))
    if pb:
        parts.append(pb)
    lessons = memory.lessons_for(mem, ('content_rule', 'style_rule'), section_keys)
    if lessons:
        parts.append(prompts.lessons_block(lessons))
    if mem.get('prior_reviews'):
        parts.append(prompts.reviews_block(mem['prior_reviews']))
    regen = state.get('regen')
    if regen and regen.get('review'):
        parts.append('THIS IS A REGENERATION. The reviewer rejected the previous version with this feedback; fix every point:\n'
                     + json.dumps(regen['review'], ensure_ascii=False, default=str))
        if regen.get('previous_brief'):
            parts.append('PREVIOUS VERSION (for reference, do not copy its faults):\n'
                         + json.dumps(regen['previous_brief'], ensure_ascii=False, default=str)[:12000])
    if mem.get('exemplars'):
        parts.append('APPROVED EXEMPLARS (match this style and depth):\n' +
                     '\n---\n'.join(f"[{e['company']} v{e['version']}]\n{e['brief']}" for e in mem['exemplars']))
    q = state.get('quality') or {}
    if q.get('needs_revision') and q.get('issues'):
        parts.append('QUALITY REVIEW OF YOUR PREVIOUS DRAFT. Fix every blocking issue:\n' +
                     '\n'.join(f"- [{i['severity']}] {i['section']}: {i['issue']} -> {i.get('fix', '')}" for i in q['issues']))
        if q.get('previous_brief'):
            parts.append('YOUR PREVIOUS DRAFT:\n' + json.dumps(q['previous_brief'], ensure_ascii=False, default=str)[:16000])
    r = state.get('render') or {}
    if r.get('needs_tighten'):
        parts.append(prompts.TIGHTEN_INSTRUCTION.format(pct=r.get('tighten_pct', 20)))
        if state.get('brief'):
            parts.append('CURRENT DRAFT TO TIGHTEN:\n' + json.dumps(state['brief'], ensure_ascii=False, default=str)[:20000])
    return '\n\n'.join(parts)


def compose(state: dict) -> dict:
    t0 = time.time()
    base = json.dumps(_inputs(state), ensure_ascii=False, default=str)
    usage_items = []

    u1 = base + '\n\nWRITE PAGE 1 (sections 01-08).\n\n' + _guidance(state, _P1_KEYS)
    p1, usage = llm.structured(llm.pro(), BriefPage1, prompts.SYSTEM_COMPOSE, u1)
    usage_items.append(dict(usage, step='compose:page1', ms=int((time.time() - t0) * 1000), model=cfg.PRO_MODEL))

    t1 = time.time()
    u2 = base + '\n\nWRITE PAGE 2 (sections 09-17).\n\n' + _guidance(state, _P2_KEYS)
    p2, usage = llm.structured(llm.pro(), BriefPage2, prompts.SYSTEM_COMPOSE, u2)
    usage_items.append(dict(usage, step='compose:page2', ms=int((time.time() - t1) * 1000), model=cfg.PRO_MODEL))

    brief = {'page1': p1.model_dump(), 'page2': p2.model_dump(), 'derived_fields': ['s15', 's17']}
    mem = state.get('memory') or {}
    brief['lesson_ids'] = [l['id'] for l in memory.lessons_for(mem, ('content_rule', 'style_rule'), _P1_KEYS + _P2_KEYS)]

    quality = dict(state.get('quality') or {})
    render = dict(state.get('render') or {})
    if quality.get('needs_revision'):
        quality['needs_revision'] = False
        quality['revision'] = int(quality.get('revision', 0)) + 1
    if render.get('needs_tighten'):
        render['needs_tighten'] = False
        render['tighten'] = int(render.get('tighten', 0)) + 1
        render['from_tighten'] = True   # graph routes straight to render, skipping quality
    return {'brief': brief, 'quality': quality, 'render': render, '_usage': usage_items}
