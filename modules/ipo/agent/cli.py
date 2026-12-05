"""Dev commands. From the project root:
   python -m modules.ipo.agent.cli detect          # register new DRHP rows
   python -m modules.ipo.agent.cli queue           # show filings
   python -m modules.ipo.agent.cli run <filing_id> # claim + run one filing
   python -m modules.ipo.agent.cli tick            # what the scheduler does
   python -m modules.ipo.agent.cli render <two_pager_id> out.pdf
   python -m modules.ipo.agent.cli memory          # lessons with track record + reviewer profile
   python -m modules.ipo.agent.cli rerender        # re-render every stored brief with the current layout
"""
import json
import logging
import os
import sys

os.environ.setdefault('DELIVERY_SCHEDULER_ENABLED', 'false')
logging.basicConfig(level=logging.WARNING, format='%(asctime)s %(levelname)s %(name)s: %(message)s')
logging.getLogger('modules.ipo.agent').setLevel(logging.INFO)


def main(argv):
    from database import get_session
    from modules.ipo.agent import detector, graph, scheduler
    from modules.ipo.agent.models import ensure_tables
    ensure_tables()
    cmd = argv[1] if len(argv) > 1 else 'queue'
    if cmd == 'detect':
        print(json.dumps(detector.detect_new(), indent=2))
    elif cmd == 'queue':
        from modules.ipo.agent import repository
        db = get_session()
        try:
            for f in repository.filings_queue(db, 50):
                print(f"#{f['id']:<4} {str(f['report_date']):10s} {f['status']:10s} elig={str(f['eligible']):5s} "
                      f"att={f['attempts']} {f['company_name'][:45]:45s} {f['doc_label'] or ''} {('| ' + (f['skip_reason'] or f['last_error'] or ''))[:80]}")
        finally:
            db.close()
    elif cmd == 'run':
        fid = int(argv[2])
        db = get_session()
        try:
            if '--force' in argv:
                detector.requeue_manual(db, fid)
            ok = detector.claim(db, fid, detector.worker_id())
        finally:
            db.close()
        if not ok:
            print('could not claim filing (status must be queued/failed; use --force)')
            return 1
        print(json.dumps(graph.run_filing(fid, triggered_by='cli'), indent=2, default=str))
    elif cmd == 'tick':
        print(json.dumps(scheduler.tick(triggered_by='cli'), indent=2, default=str))
    elif cmd == 'render':
        from modules.ipo.agent import render
        from modules.ipo.agent.models import TwoPager
        db = get_session()
        try:
            tp = db.query(TwoPager).get(int(argv[2]))
            bj = tp.brief_json
            meta = {'company': tp.company_name, 'drhp_listed': '', 'segment': 'Mainboard', 'industry': (tp.methodology_json or {}).get('industry', ''),
                    'lead_managers': '', 'issue_size': '', 'generated': str(tp.generated_at)[:16], 'prompt_version': (tp.methodology_json or {}).get('prompt_version'),
                    'version': tp.version}
            out = argv[3] if len(argv) > 3 else f'two_pager_{tp.id}.pdf'
            with open(out, 'wb') as f:
                f.write(render.build_pdf(bj['brief'], {'screen': bj.get('screen'), 'findings': bj.get('findings')}, meta))
            print('wrote', out)
        finally:
            db.close()
    elif cmd == 'memory':
        from modules.ipo.agent import memory, graph as g
        db = get_session()
        try:
            from modules.ipo.agent.models import AgentLesson
            ls = db.query(AgentLesson).order_by(AgentLesson.active.desc(), AgentLesson.confidence.desc()).all()
            print(f"{len(ls)} lessons ({sum(1 for l in ls if l.active)} active)")
            for l in ls:
                print(f"  #{l.id:<3} {'on ' if l.active else 'off'} conf={l.confidence:.2f} applied={l.applied_count or 0} ok={l.approved_count or 0} bad={l.rejected_count or 0} "
                      f"emb={'y' if l.embedding else 'n'} [{l.kind}/{l.scope}] {l.lesson[:110]}")
        finally:
            db.close()
        prof = g.setting_get('reviewer_profile')
        print("\nreviewer profile:", json.dumps(prof, indent=1, ensure_ascii=False, default=str)[:3000] if prof else 'none yet')
    elif cmd == 'rerender':
        from modules.ipo.agent import render
        from modules.ipo.agent.models import TwoPager
        from modules.ipo import s3 as ipo_s3
        import io
        import pypdfium2 as pdfium
        from sqlalchemy import text
        db = get_session()
        try:
            for tp in db.query(TwoPager).filter(TwoPager.status != 'superseded').order_by(TwoPager.id).all():
                bj = tp.brief_json
                meta = render.meta_from_brief(tp)
                pages = None
                for factor in (1.0, 0.94, 0.89):
                    b = render.build_pdf(bj['brief'], {'screen': bj.get('screen'), 'findings': bj.get('findings')}, meta, compact=factor)
                    pages = len(pdfium.PdfDocument(io.BytesIO(b)))
                    if pages <= 2:
                        break
                key = ipo_s3._key_from_url(tp.s3_pdf_url, ipo_s3.config.S3_BUCKET_NAME)
                ipo_s3.upload_bytes(key, b, 'application/pdf')
                db.execute(text('UPDATE ipo.two_pagers SET page_count=:n WHERE id=:id'), {'n': pages, 'id': tp.id})
                db.commit()
                print(f"  #{tp.id} {tp.company_name[:40]:40s} -> {pages} pages (compact {factor}) re-uploaded")
        finally:
            db.close()
    else:
        print(__doc__)
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
