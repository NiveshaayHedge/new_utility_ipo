"""Graph assembly and the per-filing runner.

fetch -> (duplicate | extract) -> recall -> plan -> research -> analyse ->
compose -> quality -> (compose | render) -> (compose[tighten] -> render | store) -> END

Every node is wrapped to log an agent_runs row and fold its LLM usage into
the trace. Checkpoints go to Postgres (schema ipo_agent) for traceability;
each attempt uses a fresh thread_id and re-runs from the start, which keeps
the nodes free of resume logic (a full run is ~10 minutes)."""
from __future__ import annotations

import logging
import time
from datetime import datetime, timezone

from sqlalchemy import text

from database import get_session
from modules.ipo.agent import config as cfg, detector
from modules.ipo.agent.models import AgentRun, DrhpFiling, TwoPager, TwoPagerReview
from modules.ipo.agent.state import AgentState

logger = logging.getLogger(__name__)


class NodeError(Exception):
    def __init__(self, node: str, err: Exception):
        super().__init__(f'{node}: {err}')
        self.node = node
        self.err = err


def _log_start(state: dict, node: str) -> int | None:
    db = get_session()
    try:
        r = AgentRun(filing_id=state.get('filing_id'), thread_id=state.get('thread_id'), node=node, status='started')
        db.add(r)
        db.commit()
        return r.id
    except Exception as e:  # noqa: BLE001
        logger.warning(f'agent_runs insert failed: {e}')
        db.rollback()
        return None
    finally:
        db.close()


def _log_end(run_id: int | None, status: str, error: str | None = None, meta: dict | None = None, two_pager_id: int | None = None):
    if run_id is None:
        return
    db = get_session()
    try:
        r = db.query(AgentRun).get(run_id)
        if r is not None:
            r.status = status
            r.finished_at = datetime.now(timezone.utc)
            r.duration_ms = int((r.finished_at - r.started_at).total_seconds() * 1000) if r.started_at else None
            r.error = (error or '')[:4000] or None
            r.meta = meta
            r.two_pager_id = two_pager_id
            db.commit()
    except Exception as e:  # noqa: BLE001
        logger.warning(f'agent_runs update failed: {e}')
        db.rollback()
    finally:
        db.close()


def traced(name: str, fn):
    def wrapped(state: dict) -> dict:
        run_id = _log_start(state, name)
        t0 = time.time()
        try:
            out = fn(state) or {}
        except Exception as e:  # noqa: BLE001
            _log_end(run_id, 'error', error=f'{type(e).__name__}: {e}')
            raise NodeError(name, e) from e
        usage_items = out.pop('_usage', None) or []
        trace = list(state.get('trace') or []) + [dict(u, node=name) for u in usage_items]
        out['trace'] = trace
        ms = int((time.time() - t0) * 1000)
        _log_end(run_id, 'ok', meta={'ms': ms, 'usage': usage_items, 'warnings': out.get('warnings')},
                 two_pager_id=(out.get('stored') or {}).get('two_pager_id'))
        return out
    wrapped.__name__ = name
    return wrapped


def duplicate_node(state: dict) -> dict:
    pdf = state.get('pdf') or {}
    db = get_session()
    try:
        detector.mark_duplicate(db, state['filing_id'], pdf['duplicate_of'], pdf.get('sha256') or '')
    finally:
        db.close()
    return {'stored': {'duplicate_of': pdf['duplicate_of']}, '_usage': [{'step': 'duplicate', 'ms': 0}]}


def build_graph(checkpointer=None):
    from langgraph.graph import END, START, StateGraph
    from modules.ipo.agent.nodes.fetch import fetch
    from modules.ipo.agent.nodes.extract import extract
    from modules.ipo.agent.nodes.recall import recall
    from modules.ipo.agent.nodes.plan import plan
    from modules.ipo.agent.nodes.research import research
    from modules.ipo.agent.nodes.analyse import analyse
    from modules.ipo.agent.nodes.compose import compose
    from modules.ipo.agent.nodes.quality import quality
    from modules.ipo.agent.nodes.render_node import render_node
    from modules.ipo.agent.nodes.store import store

    g = StateGraph(AgentState)
    for name, fn in (('fetch', fetch), ('extract', extract), ('recall', recall), ('plan', plan),
                     ('research', research), ('analyse', analyse), ('compose', compose), ('quality', quality),
                     ('render', render_node), ('store', store), ('duplicate', duplicate_node)):
        g.add_node(name, traced(name, fn))
    g.add_edge(START, 'fetch')
    g.add_conditional_edges('fetch', lambda s: 'duplicate' if (s.get('pdf') or {}).get('duplicate_of') else 'extract',
                            {'duplicate': 'duplicate', 'extract': 'extract'})
    g.add_edge('duplicate', END)
    for a, b in (('extract', 'recall'), ('recall', 'plan'), ('plan', 'research'), ('research', 'analyse'),
                 ('analyse', 'compose')):
        g.add_edge(a, b)
    # A tighten rewrite only shortens prose; it goes straight back to render.
    g.add_conditional_edges('compose', lambda s: 'render' if (s.get('render') or {}).get('from_tighten') else 'quality',
                            {'render': 'render', 'quality': 'quality'})
    g.add_conditional_edges('quality', lambda s: 'compose' if (s.get('quality') or {}).get('needs_revision') else 'render',
                            {'compose': 'compose', 'render': 'render'})
    g.add_conditional_edges('render', lambda s: 'compose' if (s.get('render') or {}).get('needs_tighten') else 'store',
                            {'compose': 'compose', 'store': 'store'})
    g.add_edge('store', END)
    return g.compile(checkpointer=checkpointer)


def _iso(v):
    return v.isoformat() if hasattr(v, 'isoformat') else v


def load_context(db, filing_id: int) -> tuple[dict, dict, dict | None]:
    f = db.query(DrhpFiling).get(filing_id)
    if f is None:
        raise ValueError(f'filing {filing_id} not found')
    filing = {c.name: _iso(getattr(f, c.name)) for c in DrhpFiling.__table__.columns}
    pipeline = detector.pipeline_match(db, f.company_key)
    if pipeline:
        pipeline = {k: _iso(v) for k, v in pipeline.items()}
    earlier = []
    for e in (db.query(DrhpFiling).filter(DrhpFiling.company_key == f.company_key, DrhpFiling.id != f.id)
              .order_by(DrhpFiling.report_date.desc()).limit(5).all()):
        tp = (db.query(TwoPager).filter(TwoPager.filing_id == e.id).order_by(TwoPager.version.desc()).first())
        earlier.append({'filing_id': e.id, 'report_date': _iso(e.report_date), 'status': e.status, 'doc': e.doc_label,
                        'verdict': tp.action_verdict if tp else None, 'moat': tp.moat_verdict if tp else None})
    company = {'name': f.company_name, 'key': f.company_key, 'report_date': _iso(f.report_date),
               'segment': f.segment or 'mainboard', 'pipeline': pipeline, 'earlier_filings': earlier}
    regen = None
    if f.regen_of_two_pager_id:
        tp = db.query(TwoPager).get(f.regen_of_two_pager_id)
        if tp is not None:
            rv = (db.query(TwoPagerReview).filter(TwoPagerReview.two_pager_id == tp.id)
                  .order_by(TwoPagerReview.created_at.desc()).first())
            regen = {'two_pager_id': tp.id, 'version': tp.version,
                     'previous_brief': {'page1': (tp.brief_json or {}).get('brief', {}).get('page1'),
                                        'page2': (tp.brief_json or {}).get('brief', {}).get('page2'),
                                        'screen': (tp.brief_json or {}).get('screen')},
                     'review': ({'decision': rv.decision, 'overall_feedback': rv.overall_feedback,
                                 'section_feedback': rv.section_feedback, 'tags': rv.tags,
                                 'company_verdict': rv.company_verdict, 'company_verdict_reason': rv.company_verdict_reason,
                                 'reviewer': rv.reviewer_name or rv.reviewer_email} if rv else None)}
    return filing, company, regen


def run_filing(filing_id: int, triggered_by: str = 'scheduler') -> dict:
    """Run the full graph for one already-claimed filing. Never raises."""
    from langgraph.checkpoint.postgres import PostgresSaver
    db = get_session()
    try:
        filing, company, regen = load_context(db, filing_id)
    finally:
        db.close()
    thread_id = f"filing-{filing_id}-a{filing.get('attempts') or 0}-{int(time.time())}"
    state: dict = {'filing_id': filing_id, 'attempt': filing.get('attempts') or 0, 'triggered_by': triggered_by,
                   'thread_id': thread_id, 'filing': filing, 'company': company, 'regen': regen,
                   'warnings': [], 'trace': []}
    logger.warning(f'[ipo-agent] run start filing={filing_id} company={company["name"]!r} thread={thread_id}')
    t0 = time.time()
    try:
        with PostgresSaver.from_conn_string(cfg.CHECKPOINT_DSN) as saver:
            saver.setup()
            app = build_graph(saver)
            result = app.invoke(state, config={'configurable': {'thread_id': thread_id}, 'recursion_limit': 60})
        stored = result.get('stored') or {}
        db = get_session()
        try:
            if not stored.get('duplicate_of'):
                detector.mark_generated(db, filing_id, thread_id)
        finally:
            db.close()
        out = {'ok': True, 'filing_id': filing_id, 'thread_id': thread_id, 'ms': int((time.time() - t0) * 1000),
               'two_pager_id': stored.get('two_pager_id'), 'version': stored.get('version'),
               'duplicate_of': stored.get('duplicate_of'), 'warnings': result.get('warnings')}
        logger.warning(f'[ipo-agent] run done {out}')
        return out
    except NodeError as e:
        msg = f'{type(e.err).__name__}: {e.err}'
        logger.error(f'[ipo-agent] run failed at {e.node} for filing {filing_id}: {msg}', exc_info=True)
        db = get_session()
        try:
            detector.mark_failed(db, filing_id, e.node, msg, thread_id)
        finally:
            db.close()
        return {'ok': False, 'filing_id': filing_id, 'node': e.node, 'error': msg, 'thread_id': thread_id}
    except Exception as e:  # noqa: BLE001
        logger.error(f'[ipo-agent] run crashed for filing {filing_id}: {e}', exc_info=True)
        db = get_session()
        try:
            detector.mark_failed(db, filing_id, 'graph', f'{type(e).__name__}: {e}', thread_id)
        finally:
            db.close()
        return {'ok': False, 'filing_id': filing_id, 'node': 'graph', 'error': str(e), 'thread_id': thread_id}


def setting_set(key: str, value) -> None:
    db = get_session()
    try:
        db.execute(text("""
            INSERT INTO ipo.agent_settings (key, value, updated_at) VALUES (:k, CAST(:v AS jsonb), now())
            ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()
        """), {'k': key, 'v': __import__('json').dumps(value, default=str)})
        db.commit()
    finally:
        db.close()


def setting_get(key: str):
    db = get_session()
    try:
        row = db.execute(text('SELECT value FROM ipo.agent_settings WHERE key = :k'), {'k': key}).first()
        return row[0] if row else None
    finally:
        db.close()
