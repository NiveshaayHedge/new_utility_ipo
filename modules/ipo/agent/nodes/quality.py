"""quality: deterministic house-rule checks, then the reviewing-partner rubric."""
from __future__ import annotations

import json
import re
import time

from modules.ipo.agent import config as cfg, llm, memory, prompts
from modules.ipo.agent.schemas import ACTION_VERDICTS, MOAT_VERDICTS, QualityReview

_STUB_RX = re.compile(r'(three|six|nine|\d{1,2})[- ]months?(\s+period)?\s+(ended|ending|to)\s+\w+\s*\d{1,2}?,?\s*\d{4}|'
                      r'(three|six|nine|\d{1,2})[- ]months?(\s+period)?\s+(ended|ending|to)\s+\d{1,2}\s+\w+,?\s+\d{4}|'
                      r'(quarter|half[- ]year|period|9M|H1|Q[1-4])\s+(ended|ending|to)\s+\w+', re.I)
_COMMODITY_RX = re.compile(r'commodit|price[- ]taker|undifferentiated|tender|trading (business|nature)|thin margin|low[- ]margin', re.I)
_FY_ONLY_RX = re.compile(r'^\s*(FY|Fiscal)\s*\d{2,4}\s*$', re.I)


def _bps(v: str) -> float | None:
    m = re.search(r'-?\d+(?:\.\d+)?', str(v or '').replace(',', ''))
    return abs(float(m.group())) if m else None


def deterministic_checks(brief: dict, analysis: dict) -> list[dict]:
    issues: list[dict] = []
    p1, p2 = brief.get('page1', {}) or {}, brief.get('page2', {}) or {}
    sc = (analysis or {}).get('screen', {}) or {}
    findings = (analysis or {}).get('findings') or []

    def blocking(section, issue, fix=''):
        issues.append({'severity': 'blocking', 'section': section, 'issue': issue, 'fix': fix, 'source': 'rule'})

    def minor(section, issue, fix=''):
        issues.append({'severity': 'minor', 'section': section, 'issue': issue, 'fix': fix, 'source': 'rule'})

    for key, val in (('s01', p1.get('s01_one_line')), ('s02', p1.get('s02_what_it_does')),
                     ('s03', p1.get('s03_how_it_makes_money')), ('s13', p2.get('s13_offer_summary')),
                     ('s16', p2.get('s16_legal')), ('s17', p2.get('s17_status'))):
        if not (val or '').strip():
            blocking(key, 'section is empty', "write the content or 'not disclosed in DRHP'")
    if len((p1.get('s02_what_it_does') or '').split()) > 140:
        minor('s02', 'over 140 words', 'tighten to about 100 words')

    for c in p1.get('s07_claims') or []:
        if not (c.get('exact_scope') or '').strip() or not (c.get('source') or '').strip():
            blocking('s07', f"claim without scope or source: {c.get('claim', '')[:80]}",
                     'add exact scope and author/page, or drop the claim')
        if (c.get('commissioned_by_issuer') or 'unknown') not in ('yes', 'no', 'unknown'):
            minor('s07', 'commissioned flag must be yes/no/unknown')
    if not (p1.get('s07_claims') or []) and not (p1.get('s07_note') or '').strip():
        blocking('s07', 'no market-position claims and no note saying where you looked',
                 "state 'no share data in the DRHP' and the sections checked")

    cols = p2.get('s09_columns') or []
    if not cols:
        blocking('s09', 'financial table has no columns')
    for col in cols:
        if _FY_ONLY_RX.match(col or ''):
            continue
        if not _STUB_RX.search(col or ''):
            blocking('s09', f"column '{col}' is neither a fiscal year nor an exact stub period",
                     "label stubs like 'three months ended 30 June 2026'")
    for row in p2.get('s09_rows') or []:
        vals = row.get('values') or []
        if cols and len(vals) != len(cols):
            minor('s09', f"row '{row.get('metric')}' has {len(vals)} values for {len(cols)} columns")
        if any(re.search(r'annualis|annualiz', str(v), re.I) for v in vals):
            blocking('s09', f"row '{row.get('metric')}' contains an annualised figure", 'remove annualisation')

    for mm in p2.get('s10_margin_moves') or []:
        b = _bps(mm.get('move_bps'))
        if b is not None and b > 300 and not (mm.get('mechanism') or '').strip():
            blocking('s10', f"margin move {mm.get('move_bps')} in {mm.get('period')} has no mechanism",
                     "name it or write 'unexplained in DRHP'")

    for r in p2.get('s14_ratings') or []:
        if not (r.get('agency') or '').strip():
            minor('s14', 'rating row without agency')
    if not (p2.get('s14_ratings') or []) and not (p2.get('s14_note') or '').strip():
        blocking('s14', 'no ratings and no note', "write 'unrated' or 'no rationale found' and where you looked")
    if len(p2.get('s15_risks') or []) < 3:
        blocking('s15', 'fewer than three risks')

    if sc.get('moat_verdict') not in MOAT_VERDICTS:
        blocking('screen', f"moat verdict '{sc.get('moat_verdict')}' outside vocabulary")
    if sc.get('action_verdict') not in ACTION_VERDICTS:
        blocking('screen', f"action verdict '{sc.get('action_verdict')}' outside vocabulary")
    if sc.get('moat_verdict') == 'Low' and not sc.get('share_established'):
        # Rule 6: Low needs evidence of a commodity position; absence of share data alone is Unclear.
        if _COMMODITY_RX.search(sc.get('moat_reason') or ''):
            minor('screen', 'moat Low without an established share: keep only if the commodity-position evidence is explicit in the reason')
        else:
            blocking('screen', 'moat Low while share position not established and no commodity evidence given',
                     'Unclear, never Low, without evidence of a commodity position')
    strong_moat = sc.get('moat_verdict') in ('High', 'Medium')
    weak_action = sc.get('action_verdict') in ('Second tier', 'Skip', 'AVOID')
    weak_moat = sc.get('moat_verdict') in ('Low', 'Unclear')
    strong_action = sc.get('action_verdict') in ('TOP PRIORITY', 'HIGH PRIORITY')
    if (strong_moat and weak_action) or (weak_moat and strong_action):
        if not (sc.get('deciding_fact') or '').strip():
            blocking('screen', 'moat and action disagree but no deciding fact is named')
    if len(findings) < 13:
        minor('screen', f'only {len(findings)} of 13 findings present')
    for f in findings:
        if not (f.get('where_looked') or '').strip():
            minor('screen', f"finding {f.get('test_id')} has no where-looked")
    return issues


def quality(state: dict) -> dict:
    t0 = time.time()
    brief, analysis = state.get('brief') or {}, state.get('analysis') or {}
    q = dict(state.get('quality') or {})
    issues = deterministic_checks(brief, analysis)
    mem = state.get('memory') or {}
    lessons = memory.lessons_for(mem, ('quality_check',))
    user = json.dumps({'brief': brief, 'screen': analysis.get('screen'), 'findings': analysis.get('findings'),
                       'rule_based_issues_already_found': issues}, ensure_ascii=False, default=str)
    if lessons:
        user += '\n\n' + prompts.lessons_block(lessons, 'ADDITIONAL CHECKS THE REVIEWERS ASKED FOR')
    pb = prompts.profile_block(mem.get('profile'))
    if pb:
        user += '\n\n' + pb
    usage = {}
    try:
        rev, usage = llm.structured(llm.pro(temperature=0.1), QualityReview, prompts.SYSTEM_QUALITY, user)
        issues += [dict(i.model_dump(), source='rubric') for i in rev.issues]
        overall = rev.overall
    except Exception as e:  # noqa: BLE001
        overall = f'rubric review failed: {str(e)[:200]}'
    blocking = sum(1 for i in issues if i['severity'] == 'blocking')
    revision = int(q.get('revision', 0))
    needs = blocking > 0 and revision < cfg.MAX_QUALITY_REVISIONS
    q.update({'issues': issues, 'blocking': blocking, 'overall': overall, 'passes': blocking == 0,
              'needs_revision': needs, 'revision': revision,
              'previous_brief': brief if needs else None,
              'history': (q.get('history') or []) + [{'revision': revision, 'blocking': blocking, 'issues': len(issues)}],
              'lesson_ids': [l['id'] for l in lessons]})
    return {'quality': q, '_usage': [dict(usage, step='quality', ms=int((time.time() - t0) * 1000), model=cfg.PRO_MODEL)]}
