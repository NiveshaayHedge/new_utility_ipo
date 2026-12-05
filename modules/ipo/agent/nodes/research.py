"""research: external lookups via Gemini Google-Search grounding, parsed
into strict schemas by the fast model. Bounded by MAX_GROUNDED_QUERIES; a
failed lookup becomes a warning, never a failed run."""
from __future__ import annotations

import json
import logging
import time

from modules.ipo.agent import config as cfg, llm, prompts
from modules.ipo.agent.schemas import CompetitorResearch, PeerResearch, RatingsResearch

logger = logging.getLogger(__name__)


def _parse(schema, question: str, grounded: dict):
    user = (f"QUESTION ASKED: {question}\n\nWEB RESEARCH ANSWER:\n{grounded['text']}\n\n"
            f"SOURCES:\n" + '\n'.join(f"- {s.get('title')}: {s.get('uri')}" for s in grounded.get('sources', [])))
    obj, usage = llm.structured(llm.fast(temperature=0.0), schema, prompts.SYSTEM_RESEARCH_PARSE, user)
    return obj.model_dump(), usage


def research(state: dict) -> dict:
    t_all = time.time()
    plan = state.get('plan') or {}
    ex = state.get('extracts') or {}
    company = state['company']
    legal = (ex.get('business') or {}).get('legal_name') or company['name']
    what = ((ex.get('business') or {}).get('one_line') or '')[:300]
    out: dict = {'queries': [], 'sources': []}
    usage_items = []
    warnings = list(state.get('warnings') or [])
    budget = cfg.MAX_GROUNDED_QUERIES

    def run(kind: str, question: str, schema):
        nonlocal budget
        if budget <= 0:
            warnings.append(f'research budget exhausted before {kind}')
            return None
        budget -= 1
        t0 = time.time()
        try:
            g = llm.grounded_search(question)
            parsed, pu = _parse(schema, question, g)
            out['queries'].append({'kind': kind, 'question': question, 'ms': g['ms'], 'sources': g['sources'][:10]})
            out['sources'].extend(g['sources'][:10])
            usage_items.append(dict(g['usage'], step=f'research:{kind}:search', ms=g['ms'], model=g['model']))
            usage_items.append(dict(pu, step=f'research:{kind}:parse', ms=int((time.time() - t0) * 1000) - g['ms'],
                                    model=cfg.FAST_MODEL))
            return parsed
        except Exception as e:  # noqa: BLE001
            logger.warning(f'research {kind} failed: {e}')
            warnings.append(f'research {kind} failed: {str(e)[:160]}')
            return None

    if plan.get('run_ratings', True):
        q = (f"Credit rating rationales published in the last 24 months for '{legal}' (India), by CRISIL, CARE Ratings, "
             f"ICRA, Acuite, India Ratings or Infomerics. For each: agency, date, rating, outlook, rating action, and any remarks "
             f"on capacity, customer concentration, debt, working capital or competitive position. Note any downgrade, "
             f"'issuer not co-operating' period, withdrawal, or an upgrade shortly before {company.get('report_date')}. "
             f"If the company is unrated or nothing is found, say so. Cite URLs.")
        out['ratings'] = run('ratings', q, RatingsResearch)

    peers = [p for p in (plan.get('peer_names') or []) if p][:4]
    if plan.get('run_peers', True) and peers:
        q = (f"For these India-listed companies: {', '.join(peers)}. Give the latest full-year return on capital employed (RoCE) "
             f"and net profit margin for each, with the fiscal year and a source URL (annual report, exchange filing, or a "
             f"reputable financial data site). Keep it to the numbers.")
        out['peers'] = run('peers', q, PeerResearch)

    if plan.get('run_competitors', True):
        cq = plan.get('competitor_query') or what
        q = (f"Which Indian companies (listed or unlisted) do substantially this: {cq}? Name up to five with approximate "
             f"revenue or capacity where known, say whether each is listed, and state how many meaningful players exist. "
             f"Company being screened: {legal}. Cite URLs.")
        out['competitors'] = run('competitors', q, CompetitorResearch)

    out['ms'] = int((time.time() - t_all) * 1000)
    return {'research': out, 'warnings': warnings, '_usage': usage_items}
