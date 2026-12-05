"""Lessons memory: what reviewers taught us, typed and scoped, plus retrieval
of approved exemplars and earlier feedback on the same company.

Lessons are routed by kind: research_check -> plan node, content_rule and
style_rule -> compose (per section when scoped), verdict_calibration ->
analyse, quality_check -> quality. That is what makes feedback change the
process rather than only the wording of a prompt."""
from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timezone

from sqlalchemy import text

from database import get_session
from modules.ipo.agent import config as cfg, llm, prompts
from modules.ipo.agent.models import AgentLesson, DrhpFiling, TwoPager, TwoPagerReview
from modules.ipo.agent.schemas import Distillation, LESSON_KINDS, ReviewerProfile, SECTION_LABELS

logger = logging.getLogger(__name__)


def _lesson_dict(l: AgentLesson) -> dict:
    return {'id': l.id, 'lesson': l.lesson, 'kind': l.kind, 'scope': l.scope,
            'section_key': l.section_key, 'polarity': l.polarity,
            'confidence': round(l.confidence or 0.5, 2), 'evidence_count': l.evidence_count,
            'applied': l.applied_count or 0, 'approved': l.approved_count or 0, 'rejected': l.rejected_count or 0}


def _decayed(l: AgentLesson, now: datetime) -> float:
    """Confidence decays toward half after LESSON_HALF_LIFE_DAYS without confirmation."""
    base = l.confidence or 0.5
    ref = l.last_confirmed_at or l.created_at
    if not ref:
        return base
    days = max(0.0, (now - ref).total_seconds() / 86400)
    return base * (0.5 ** (days / cfg.LESSON_HALF_LIFE_DAYS)) + base * 0.5 * (1 - 0.5 ** (days / cfg.LESSON_HALF_LIFE_DAYS))


def _score(l: AgentLesson, now: datetime, industry_scope: str | None, company_key: str, sim: float = 0.0) -> float:
    score = _decayed(l, now)
    if l.scope == f'company:{company_key}':
        score += 0.25
    elif industry_scope and l.scope == industry_scope:
        score += 0.15
    if (l.applied_count or 0) >= 2:
        # track record: share of applications that ended in approval
        rate = (l.approved_count or 0) / max(1, (l.approved_count or 0) + (l.rejected_count or 0))
        score += 0.15 * (rate - 0.5)
    return score + 0.3 * sim


def _industry_scope(industry: str | None) -> str | None:
    return f"industry:{industry.strip().lower()}" if industry else None


def recall(db, company_key: str, industry: str | None, query_text: str | None = None) -> dict:
    """What the agent should remember for this filing.

    Lessons come from two directions and are merged: by scope (global, this
    industry, this company, per section) and by meaning (embedding similarity
    between the company description and each lesson). Each lesson is scored by
    decayed confidence, scope match, track record and similarity, then capped
    per bucket. Exemplars are approved briefs of the most similar companies.
    The reviewer profile is the synthesised picture of what reviewers want."""
    now = datetime.now(timezone.utc)
    ind_scope = _industry_scope(industry)
    scopes = {'global', f'company:{company_key}'} | ({ind_scope} if ind_scope else set())
    active = (db.query(AgentLesson).filter(AgentLesson.active.is_(True)).all())

    qvec = None
    if query_text:
        qvec = llm.embed([query_text], task='RETRIEVAL_QUERY')[0]
    sims = {l.id: (llm.cosine(qvec, l.embedding) if (qvec and l.embedding) else 0.0) for l in active}

    scored = []
    for l in active:
        in_scope = l.scope in scopes or l.scope.startswith('section:')
        semantic = sims[l.id] >= cfg.SEMANTIC_MIN_SIMILARITY
        if not (in_scope or semantic):
            continue
        d = _lesson_dict(l)
        d['score'] = round(_score(l, now, ind_scope, company_key, sims[l.id]), 3)
        d['similarity'] = round(sims[l.id], 2)
        d['via'] = 'scope' if in_scope else 'semantic'
        scored.append(d)
    scored.sort(key=lambda d: d['score'], reverse=True)

    caps = cfg.LESSON_CAPS
    picked, counts, per_section = [], {'global': 0, 'industry': 0, 'company': 0, 'semantic': 0}, {}
    for d in scored:
        sc = d['scope']
        if d['via'] == 'semantic':
            bucket = 'semantic'
        elif sc == 'global':
            bucket = 'global'
        elif sc.startswith('industry:'):
            bucket = 'industry'
        elif sc.startswith('company:'):
            bucket = 'company'
        else:
            k = sc.split(':', 1)[1]
            if per_section.get(k, 0) < caps['section']:
                picked.append(d); per_section[k] = per_section.get(k, 0) + 1
            continue
        if counts[bucket] < caps[bucket]:
            picked.append(d); counts[bucket] += 1

    by_kind: dict[str, list[dict]] = {k: [] for k in LESSON_KINDS}
    by_section: dict[str, list[dict]] = {}
    for d in picked:
        by_kind.setdefault(d['kind'], []).append(d)
        if d['scope'].startswith('section:'):
            by_section.setdefault(d['scope'].split(':', 1)[1], []).append(d)

    # Exemplars: approved briefs of the most similar companies (fallback: same industry, then recency).
    approved = (db.query(TwoPager).filter(TwoPager.status == 'approved')
                .order_by(TwoPager.reviewed_at.desc().nullslast(), TwoPager.id.desc()).limit(40).all())
    def ex_key(t):
        sim = llm.cosine(qvec, t.company_embedding) if (qvec and t.company_embedding) else 0.0
        same_ind = 1 if (industry and (t.methodology_json or {}).get('industry', '').lower() == industry.lower()) else 0
        return (sim + 0.2 * same_ind, t.id)
    exemplars = []
    for t in sorted(approved, key=ex_key, reverse=True)[:cfg.EXEMPLAR_COUNT]:
        exemplars.append({'two_pager_id': t.id, 'company': t.company_name, 'version': t.version,
                          'industry': (t.methodology_json or {}).get('industry'),
                          'similarity': round(llm.cosine(qvec, t.company_embedding), 2) if (qvec and t.company_embedding) else None,
                          'brief': compact_brief(t.brief_json, 2600)})

    prior_reviews = []
    rows = (db.query(TwoPagerReview, TwoPager.version, TwoPager.company_key)
            .join(TwoPager, TwoPager.id == TwoPagerReview.two_pager_id)
            .filter(TwoPager.company_key == company_key)
            .order_by(TwoPagerReview.created_at.desc()).limit(6).all())
    for rv, version, _ck in rows:
        prior_reviews.append({'review_id': rv.id, 'decision': rv.decision, 'version': version,
                              'overall_feedback': rv.overall_feedback, 'section_feedback': rv.section_feedback,
                              'tags': rv.tags, 'created_at': rv.created_at.isoformat() if rv.created_at else ''})

    return {'lessons': picked, 'by_kind': by_kind, 'by_section': by_section,
            'lesson_ids': [d['id'] for d in picked], 'exemplars': exemplars,
            'exemplar_ids': [e['two_pager_id'] for e in exemplars], 'prior_reviews': prior_reviews,
            'profile': get_profile(), 'query_embedding_ok': qvec is not None,
            'candidates_considered': len(active)}


def get_profile() -> dict | None:
    from modules.ipo.agent.graph import setting_get
    try:
        return setting_get('reviewer_profile')
    except Exception:  # noqa: BLE001
        return None


def record_applied(two_pager_id: int, lesson_ids: list[int], company_text: str | None = None) -> None:
    """Called by the store node: bump applied counters and embed the company for exemplar matching."""
    if not lesson_ids and not company_text:
        return
    db = get_session()
    try:
        now = datetime.now(timezone.utc)
        if lesson_ids:
            for l in db.query(AgentLesson).filter(AgentLesson.id.in_(lesson_ids)).all():
                l.applied_count = (l.applied_count or 0) + 1
                l.last_applied_at = now
        if company_text:
            tp = db.get(TwoPager, two_pager_id)
            if tp is not None:
                tp.company_text = company_text[:2000]
                tp.company_embedding = llm.embed([company_text], task='RETRIEVAL_DOCUMENT')[0]
        db.commit()
    except Exception as e:  # noqa: BLE001
        logger.warning(f'record_applied failed: {e}')
        db.rollback()
    finally:
        db.close()


def compact_brief(brief_json: dict, max_chars: int) -> str:
    """A short textual view of an approved brief, for use as a style exemplar."""
    p1 = (brief_json or {}).get('brief', {}).get('page1', {}) or {}
    sc = (brief_json or {}).get('screen', {}) or {}
    parts = [f"01 {p1.get('s01_one_line', '')}", f"02 {p1.get('s02_what_it_does', '')}",
             f"03 {p1.get('s03_how_it_makes_money', '')}",
             '07 ' + '; '.join(f"{c.get('claim')} [{c.get('exact_scope')}; {c.get('source')}; commissioned={c.get('commissioned_by_issuer')}]"
                               for c in (p1.get('s07_claims') or [])[:3]),
             f"08 {p1.get('s08_differentiation', '')}",
             f"SCREEN moat={sc.get('moat_verdict')} action={sc.get('action_verdict')} deciding={sc.get('deciding_fact', '')}"]
    s = '\n'.join(parts)
    return s[:max_chars]


def lessons_for(memory: dict, kinds: tuple[str, ...], section_keys: tuple[str, ...] = ()) -> list[dict]:
    out = []
    for k in kinds:
        out.extend(memory.get('by_kind', {}).get(k, []))
    for s in section_keys:
        out.extend(memory.get('by_section', {}).get(s, []))
    seen, uniq = set(), []
    for l in out:
        if l['id'] not in seen:
            seen.add(l['id']); uniq.append(l)
    return uniq


# ── Learning from a review ──────────────────────────────────────────────────

def distil_review(review_id: int) -> dict:
    """Turn one review into lesson operations and apply them. Safe to re-run."""
    db = get_session()
    try:
        rv = db.query(TwoPagerReview).get(review_id)
        if rv is None:
            return {'error': 'review not found'}
        tp = db.query(TwoPager).get(rv.two_pager_id)
        filing = db.query(DrhpFiling).get(rv.filing_id)
        industry = (tp.methodology_json or {}).get('industry') if tp else None
        active_lessons = db.query(AgentLesson).filter(AgentLesson.active.is_(True)).order_by(AgentLesson.id).all()
        existing = [_lesson_dict(l) for l in active_lessons[:150]]
        applied_ids = ((tp.methodology_json or {}).get('lessons_applied') or []) if tp else []

        # Which existing lessons are closest in meaning to this feedback? Handing the
        # distiller explicit candidates is what keeps the memory from filling with near-duplicates.
        feedback_text = ' '.join(filter(None, [rv.overall_feedback or ''] +
                                        [f"{k}: {v.get('comment', '')}" for k, v in (rv.section_feedback or {}).items()
                                         if isinstance(v, dict) and v.get('comment')]))
        similar = []
        fvec = llm.embed([feedback_text], task='RETRIEVAL_QUERY')[0] if feedback_text.strip() else None
        if fvec:
            ranked = sorted(((llm.cosine(fvec, l.embedding), l) for l in active_lessons if l.embedding),
                            key=lambda x: x[0], reverse=True)
            similar = [dict(_lesson_dict(l), similarity=round(sim, 2)) for sim, l in ranked[:8] if sim >= 0.35]

        user = json.dumps({
            'decision': rv.decision,
            'overall_feedback': rv.overall_feedback,
            'section_feedback': rv.section_feedback,
            'tags': rv.tags,
            'company_verdict': rv.company_verdict,
            'company_verdict_reason': rv.company_verdict_reason,
            'company': {'name': filing.company_name if filing else None, 'key': filing.company_key if filing else None,
                        'industry': industry},
            'agent_screen': (tp.brief_json or {}).get('screen') if tp else None,
            'brief_compact': compact_brief(tp.brief_json, 3000) if tp else '',
            'section_labels': SECTION_LABELS,
            'lessons_applied_in_this_brief': applied_ids,
            'most_similar_existing_lessons': similar,
            'existing_active_lessons': existing,
        }, ensure_ascii=False, default=str)

        ops_applied = []
        t0 = time.time()
        if rv.decision == 'reject' or rv.overall_feedback or any(
                isinstance(v, dict) and v.get('comment') for v in (rv.section_feedback or {}).values()):
            out, usage = llm.structured(llm.pro(temperature=0.1), Distillation, prompts.SYSTEM_DISTIL, user)
            ops_applied = _apply_ops(db, out.ops, rv, applied_ids)
            summary = out.summary
        else:
            summary = 'approval without comments: reinforced applied lessons'
            usage = {}
        if rv.decision == 'approve' and applied_ids:
            ops_applied += _reinforce(db, applied_ids, rv.id)
        ops_applied += _track_effectiveness(db, rv, applied_ids)
        rv.lessons_json = {'ops': ops_applied, 'summary': summary, 'usage': usage,
                           'ms': int((time.time() - t0) * 1000), 'prompt_version': prompts.PROMPT_VERSION}
        rv.distilled_at = datetime.now(timezone.utc)
        rv.distill_error = None
        db.commit()
        result = dict(rv.lessons_json)
        db.close()
        try:
            result['profile'] = rebuild_profile()
        except Exception as e:  # noqa: BLE001
            logger.warning(f'profile rebuild failed: {e}')
        return result
    except Exception as e:  # noqa: BLE001
        logger.error(f'distil_review({review_id}) failed: {e}', exc_info=True)
        db.rollback()
        try:
            rv = db.query(TwoPagerReview).get(review_id)
            if rv is not None:
                rv.distill_error = str(e)[:2000]
                db.commit()
        except Exception:  # noqa: BLE001
            pass
        return {'error': str(e)}
    finally:
        db.close()


def _apply_ops(db, ops, rv: TwoPagerReview, applied_ids: list[int]) -> list[dict]:
    applied = []
    base_conf = 0.55 if rv.decision == 'approve' else 0.5
    for op in ops:
        kind = op.kind if op.kind in LESSON_KINDS else 'content_rule'
        scope = (op.scope or 'global').strip()
        section_key = op.section_key or (scope.split(':', 1)[1] if scope.startswith('section:') else None)
        if op.op == 'new' and op.lesson.strip():
            l = AgentLesson(lesson=op.lesson.strip(), kind=kind, scope=scope, section_key=section_key,
                            polarity=op.polarity or 'do', confidence=base_conf, evidence_count=1,
                            source_review_ids=[rv.id], created_by='agent',
                            last_confirmed_at=datetime.now(timezone.utc),
                            embedding=llm.embed([op.lesson.strip()])[0])
            db.add(l); db.flush()
            applied.append({'op': 'new', 'lesson_id': l.id, 'lesson': l.lesson, 'kind': kind, 'scope': scope})
        elif op.op == 'reinforce' and op.lesson_id:
            l = db.query(AgentLesson).get(op.lesson_id)
            if l is not None:
                l.confidence = min(0.95, (l.confidence or 0.5) + 0.1)
                l.evidence_count = (l.evidence_count or 1) + 1
                l.source_review_ids = list(set((l.source_review_ids or []) + [rv.id]))
                l.last_confirmed_at = datetime.now(timezone.utc)
                applied.append({'op': 'reinforce', 'lesson_id': l.id})
        elif op.op == 'supersede' and op.lesson_id and op.lesson.strip():
            old = db.query(AgentLesson).get(op.lesson_id)
            l = AgentLesson(lesson=op.lesson.strip(), kind=kind, scope=scope, section_key=section_key,
                            polarity=op.polarity or 'do', confidence=max(base_conf, (old.confidence if old else 0.5)),
                            evidence_count=1, source_review_ids=[rv.id], created_by='agent',
                            last_confirmed_at=datetime.now(timezone.utc),
                            embedding=llm.embed([op.lesson.strip()])[0])
            db.add(l); db.flush()
            if old is not None:
                old.active = False
                old.superseded_by = l.id
            applied.append({'op': 'supersede', 'old_id': op.lesson_id, 'lesson_id': l.id, 'lesson': l.lesson})
        elif op.op == 'deactivate' and op.lesson_id:
            l = db.query(AgentLesson).get(op.lesson_id)
            if l is not None:
                l.active = False
                applied.append({'op': 'deactivate', 'lesson_id': l.id, 'reason': op.reason})
    db.flush()
    return applied


def _reinforce(db, lesson_ids: list[int], review_id: int) -> list[dict]:
    out = []
    for lid in lesson_ids:
        l = db.query(AgentLesson).get(lid)
        if l is None or not l.active:
            continue
        l.confidence = min(0.95, (l.confidence or 0.5) + 0.05)
        l.evidence_count = (l.evidence_count or 1) + 1
        l.last_confirmed_at = datetime.now(timezone.utc)
        l.source_review_ids = list(set((l.source_review_ids or []) + [review_id]))
        out.append({'op': 'reinforce', 'lesson_id': lid, 'via': 'approval'})
    db.flush()
    return out


def _track_effectiveness(db, rv: TwoPagerReview, applied_ids: list[int]) -> list[dict]:
    """Every lesson that was applied in the reviewed brief gets a mark: approval
    counts for it; a rejection counts against it when the rejection touches the
    lesson's section (or the lesson is global). Lessons that keep failing are
    switched off automatically."""
    out = []
    if not applied_ids:
        return out
    bad_sections = {k for k, v in (rv.section_feedback or {}).items()
                    if isinstance(v, dict) and (v.get('rating') in ('bad', 'missing') or v.get('comment'))}
    for l in db.query(AgentLesson).filter(AgentLesson.id.in_(applied_ids)).all():
        if rv.decision == 'approve':
            l.approved_count = (l.approved_count or 0) + 1
            continue
        implicated = l.scope == 'global' or (l.section_key and l.section_key in bad_sections) or not bad_sections
        if implicated:
            l.rejected_count = (l.rejected_count or 0) + 1
            l.confidence = max(0.05, (l.confidence or 0.5) - 0.08)
            if (l.applied_count or 0) >= 3 and l.confidence < cfg.LESSON_DEACTIVATE_BELOW:
                l.active = False
                out.append({'op': 'auto_deactivate', 'lesson_id': l.id, 'reason': 'kept failing after being applied'})
    db.flush()
    return out


def rebuild_profile() -> dict | None:
    """Synthesise the reviewer preference profile from recent reviews + lessons."""
    from modules.ipo.agent.graph import setting_set
    db = get_session()
    try:
        rows = (db.query(TwoPagerReview, TwoPager.action_verdict, TwoPager.moat_verdict, TwoPager.company_name)
                .join(TwoPager, TwoPager.id == TwoPagerReview.two_pager_id)
                .order_by(TwoPagerReview.created_at.desc()).limit(cfg.PROFILE_REVIEW_WINDOW).all())
        if not rows:
            return None
        reviews = [{'decision': rv.decision, 'feedback': rv.overall_feedback, 'tags': rv.tags,
                    'section_feedback': rv.section_feedback, 'company_verdict': rv.company_verdict,
                    'company_verdict_reason': rv.company_verdict_reason, 'agent_action': av, 'agent_moat': mv,
                    'company': cn, 'at': rv.created_at.isoformat()[:10] if rv.created_at else None}
                   for rv, av, mv, cn in rows]
        lessons = [_lesson_dict(l) for l in db.query(AgentLesson).filter(AgentLesson.active.is_(True))
                   .order_by(AgentLesson.confidence.desc()).limit(60).all()]
        n = len(reviews)
        approvals = sum(1 for r in reviews if r['decision'] == 'approve')
        too_harsh = sum(1 for r in reviews if r['company_verdict'] == 'accept' and r['agent_action'] in ('Skip', 'AVOID'))
        too_generous = sum(1 for r in reviews if r['company_verdict'] == 'reject' and r['agent_action'] in ('TOP PRIORITY', 'HIGH PRIORITY', 'STRONG FIT'))
        tag_counts = {}
        for r in reviews:
            for t in r['tags'] or []:
                tag_counts[t] = tag_counts.get(t, 0) + 1
        stats = {'reviews': n, 'approvals': approvals, 'rejections': n - approvals,
                 'agent_too_harsh_cases': too_harsh, 'agent_too_generous_cases': too_generous,
                 'tag_counts': tag_counts}
        user = json.dumps({'stats': stats, 'reviews': reviews, 'active_lessons': lessons}, ensure_ascii=False, default=str)
        prof, usage = llm.structured(llm.pro(temperature=0.1), ReviewerProfile, prompts.SYSTEM_PROFILE, user)
        profile = prof.model_dump()
        profile.update({'review_count': n, 'stats': stats, 'updated_at': datetime.now(timezone.utc).isoformat(),
                        'prompt_version': prompts.PROMPT_VERSION, 'usage': usage})
        setting_set('reviewer_profile', profile)
        return profile
    finally:
        db.close()


def divergence_cases(db) -> list[dict]:
    """Reviews where the human's company verdict contradicts the agent's screen:
    agent said priority and the human said Reject (read first, per the framework),
    or agent said Skip/AVOID and the human said Accept (the agent was too harsh)."""
    rows = db.execute(text("""
        SELECT r.id AS review_id, r.created_at, r.reviewer_email, r.company_verdict, r.company_verdict_reason,
               t.id AS two_pager_id, t.version, t.company_name, t.action_verdict, t.moat_verdict,
               CASE WHEN r.company_verdict = 'reject' THEN 'too_generous' ELSE 'too_harsh' END AS direction
        FROM ipo.two_pager_reviews r JOIN ipo.two_pagers t ON t.id = r.two_pager_id
        WHERE (r.company_verdict = 'reject' AND t.action_verdict IN ('TOP PRIORITY','HIGH PRIORITY','STRONG FIT'))
           OR (r.company_verdict = 'accept' AND t.action_verdict IN ('Skip','AVOID'))
        ORDER BY (r.company_verdict = 'reject') DESC, r.created_at DESC LIMIT 50
    """)).mappings().all()
    return [dict(r) for r in rows]
