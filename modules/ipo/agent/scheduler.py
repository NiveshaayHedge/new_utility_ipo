"""Tick = recover stale leases, detect new DRHPs, process what is due, one
filing at a time. Guarded by an in-process lock and a Postgres advisory lock
so a manual 'Scan now' and the cron never overlap, even across instances."""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timezone

from database import engine, get_session
from modules.ipo.agent import config as cfg, detector, graph
from modules.ipo.agent.models import DrhpFiling

logger = logging.getLogger(__name__)

_busy = threading.Lock()
_scheduler = None


def tick(triggered_by: str = 'scheduler', only_filing_id: int | None = None, max_filings: int = 10) -> dict:
    if not cfg.ENABLED:
        return {'skipped': 'agent disabled'}
    if not _busy.acquire(blocking=False):
        return {'skipped': 'a tick is already running in this process'}
    t0 = time.time()
    raw = engine.raw_connection()
    try:
        cur = raw.cursor()
        cur.execute('SELECT pg_try_advisory_lock(%s)', (cfg.ADVISORY_LOCK_KEY,))
        if not cur.fetchone()[0]:
            return {'skipped': 'another instance holds the agent lock'}
        try:
            db = get_session()
            try:
                recovered = detector.recover_stale(db)
                counts = detector.detect_new(db)
                worker = detector.worker_id()
                results = []
                if only_filing_id:
                    f = db.query(DrhpFiling).get(only_filing_id)
                    targets = [f] if f is not None else []
                    for f in targets:
                        if detector.claim(db, f.id, worker):
                            results.append(graph.run_filing(f.id, triggered_by))
                        else:
                            results.append({'ok': False, 'filing_id': f.id, 'error': 'could not claim (not queued/failed)'})
                # Drain the queue: re-query after each filing so work queued during a
                # long tick (e.g. a regeneration request) is picked up before we exit.
                done_ids = {r.get('filing_id') for r in results}
                while len(results) < max_filings:
                    due = [f for f in detector.due_filings(db, 5) if f.id not in done_ids]
                    if not due:
                        break
                    f = due[0]
                    done_ids.add(f.id)
                    if detector.claim(db, f.id, worker):
                        results.append(graph.run_filing(f.id, triggered_by))
                    else:
                        results.append({'ok': False, 'filing_id': f.id, 'error': 'could not claim (not queued/failed)'})
            finally:
                db.close()
            out = {'triggered_by': triggered_by, 'recovered': recovered, 'detected': counts,
                   'processed': results, 'ms': int((time.time() - t0) * 1000),
                   'at': datetime.now(timezone.utc).isoformat()}
            try:
                graph.setting_set('last_tick', out)
            except Exception as e:  # noqa: BLE001
                logger.warning(f'could not save last_tick: {e}')
            return out
        finally:
            try:
                cur.execute('SELECT pg_advisory_unlock(%s)', (cfg.ADVISORY_LOCK_KEY,))
                raw.commit()
            except Exception:  # noqa: BLE001
                pass
    finally:
        raw.close()
        _busy.release()


def run_async(**kwargs) -> threading.Thread:
    t = threading.Thread(target=tick, kwargs=kwargs, daemon=True, name='ipo-agent-tick')
    t.start()
    return t


def start_scheduler():
    """Mon-Sun at 10:20 and 17:20 IST (after n8n), plus an hourly sweep at :45."""
    global _scheduler
    if not cfg.ENABLED or not cfg.SCHEDULER_ENABLED:
        logger.warning('[ipo-agent] scheduler disabled')
        return None
    if _scheduler is not None:
        return _scheduler
    from apscheduler.schedulers.background import BackgroundScheduler
    from apscheduler.triggers.cron import CronTrigger
    _scheduler = BackgroundScheduler(timezone='Asia/Kolkata', job_defaults={'coalesce': True, 'max_instances': 1})
    _scheduler.add_job(tick, CronTrigger(hour=','.join(str(h) for h in cfg.CRON_HOURS), minute=cfg.CRON_MINUTE),
                       id='ipo_agent_after_n8n', kwargs={'triggered_by': 'cron'})
    _scheduler.add_job(tick, CronTrigger(minute=cfg.SWEEP_MINUTE), id='ipo_agent_hourly_sweep',
                       kwargs={'triggered_by': 'sweep'})
    _scheduler.start()
    logger.warning(f'[ipo-agent] scheduler started (models pro={cfg.PRO_MODEL}, fast={cfg.FAST_MODEL})')
    return _scheduler
