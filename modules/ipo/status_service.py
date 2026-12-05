"""IPO status — one row per company, from DRHP filing to issue.

Two sources, both in `niveshaay_dash` schema `ipo`, both fed by the n8n
workflow "DRHP & RHP Scraper" (10:00 + 17:00 IST):

  ipo_pipeline      Mirror of Chittorgarh's "Upcoming IPOs - DRHP filed"
                    report (mainboard + SME). Structured fields: segment,
                    industry, lead manager, issue size, drhp_filing_date,
                    approval_date. Keyed on Chittorgarh's row id. A row that
                    stops receiving `last_updated` bumps has LEFT the feed,
                    which in practice means the issue dates were announced.

  company_reports   Every document on SEBI's DRHP and RHP listing pages, plus
                    the analyst workflow (assignment, decisions, research).
                    The scraper stores all DRHP-page documents as type 'DRHP'
                    and all RHP-page documents as type 'RHP'; the real kind
                    (Addendum, Corrigendum, UDRHP-I, ...) is in the name
                    suffix after ' - '. Rows before 2026 have no suffix.

Join key: the generated `company_norm` column on both tables.

Status is event-driven, not a fixed ladder: the latest dated stage event
wins. That matters because UDRHP is normally filed AFTER SEBI approval
(observations), and confidential pre-filings have no public DRHP at all.
Amendments (addendum / corrigendum / abridged prospectus) are shown in the
timeline but never change the stage.

Everything is computed at request time (~1,100 rows). No new tables.
"""
import logging
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from sqlalchemy import text

from database import get_session

# Display ladder (left to right). 'approved' is generic because Chittorgarh's
# "Approval Date" is SEBI observations for mainboard and exchange in-principle
# approval for SME.
STAGES = [
    ('drhp', 'DRHP'),
    ('approved', 'Approved'),
    ('udrhp', 'UDRHP'),
    ('rhp', 'RHP'),
    ('issue', 'Issue'),
]
STAGE_RANK = {k: i for i, (k, _) in enumerate(STAGES)}
STAGE_KINDS = set(STAGE_RANK)

# Kinds that appear in the timeline but do not move the stage.
AMENDMENT_KINDS = {'addendum', 'corrigendum', 'abridged'}

# A pipeline row not touched for this long after the latest run has dropped
# out of Chittorgarh's report. Runs are ~15 s, so 2 h is comfortably safe.
_LEFT_FEED_GRACE = timedelta(hours=2)
_NEW_WINDOW_DAYS = 7
_STALE_DAYS = 365

_TAG_RE = re.compile(r'<[^>]*>')
_WS_RE = re.compile(r'\s+')
_HTTP_RE = re.compile(r'^https?://', re.I)
_ROMAN = {'I': 1, 'II': 2, 'III': 3, 'IV': 4, 'V': 5}
_TO_ROMAN = {v: k for k, v in _ROMAN.items()}
_NUM_TOKEN = r'(I{1,3}|IV|V|[1-5])\b'
_PLACEHOLDERS = {'', 'null', 'none', '-', 'not assigned yet', 'not decided yet'}


# ── Text helpers ────────────────────────────────────────────────────────────

def _clean(value):
    """Strip tags/entities and collapse whitespace."""
    s = _TAG_RE.sub(' ', str(value or ''))
    s = s.replace('&amp;', '&').replace('&nbsp;', ' ')
    return _WS_RE.sub(' ', s).strip()


_SEP_RE = re.compile(r'\s+[-–—]\s+')          # ' - ', ' – ', ' — '
_ANCHOR_RE = re.compile(r'<a\b[^>]*>.*?</a>', re.I | re.S)  # attached links + their text
_LEGAL_RE = re.compile(r'^(?P<name>.*?\b(?:LIMITED|LTD|PRIVATE\s+LIMITED|PVT\.?\s*LTD)\b\.?)(?P<rest>.*)$', re.I)
_LEAD_PUNCT_RE = re.compile(r'^[\s\-–—:;,.]+')
_DOC_START_RE = re.compile(r'^(?:ADDENDUM|CORRIGENDUM|UDRHP|UPDATED|DRHP|RHP|DRAFT|PROSPECTUS|RED\s+HERRING)\b', re.I)
_OF_RE = re.compile(r'\b(?:of|on|for)\s+(?:the\s+)?', re.I)


def _strip_title(company):
    """SEBI title -> plain text: drop attached-document links (with their
    text), zero-width spaces, tags and entities."""
    s = _ANCHOR_RE.sub(' ', str(company or ''))
    return _clean(s.replace('​', ' '))


def norm_name(name):
    """Python port of the DB's generated `company_norm` expression."""
    s = _clean(name).upper().replace('&', 'AND')
    s = re.sub(r'( +(PRIVATE|PVT|LIMITED|LTD)[.]?)+$', '', s)
    return re.sub(r'[^A-Z0-9]', '', s)


def doc_parts(company, scraper_type=None):
    """Split a SEBI listing title into (company_name, document_suffix, messy).

    SEBI is inconsistent, so four shapes are handled:
      'X Limited - Addendum to DRHP'          spaced dash (also en/em dash)
      'Corrigendum to DRHP - X LIMITED'       reversed
      'Addendum to DRHP of X Limited'         prefix form
      'X Limited UDRHP-I', 'X Limited- RHP'   no spaced dash: split after the
                                              legal suffix (Limited/Ltd)
    `messy` is True whenever the DB's split_part(company, ' - ', 1) would have
    produced the wrong company name."""
    raw = _strip_title(company)

    # Prefix form: 'Addendum to the DRHP of X Limited', 'Corrigendum on X Limited'
    if _DOC_START_RE.match(raw) and not _SEP_RE.search(raw):
        m = _OF_RE.search(raw)
        if m and raw[m.end():].strip():
            return _clean(raw[m.end():]), _clean(raw[:m.start()]), True

    parts = _SEP_RE.split(raw, maxsplit=1)
    head, tail = parts[0], (parts[1] if len(parts) > 1 else '')
    if tail:
        head_is_doc = _kind_from_text(head.upper(), scraper_type) is not None
        tail_is_doc = _kind_from_text(tail.upper(), scraper_type) is not None
        if head_is_doc and not tail_is_doc:
            lm = _LEGAL_RE.match(head)
            if lm and lm.group('rest').strip():
                # 'PhonePe Limited UDRHP - I': name + doc in the head, number in the tail
                return _clean(lm.group('name')), _clean(lm.group('rest') + ' ' + tail), True
            return tail, head, True                     # reversed title
        return head, tail, False

    # No spaced dash: 'Oravel Stays Limited Udrhp-I', 'Prasol Chemicals Limited-Corrigendum to DRHP'
    lm = _LEGAL_RE.match(raw)
    if lm and lm.group('rest').strip():
        rest = _LEAD_PUNCT_RE.sub('', lm.group('rest')).strip()
        if rest and _kind_from_text(rest.upper(), scraper_type) is not None:
            return _clean(lm.group('name')), rest, True
    return raw, '', False


def _doc_key(d):
    """Join key for a company_reports row. Same value as the DB's company_norm
    for ordinary titles; differs only for reversed or en-dash titles, where the
    DB key would be wrong."""
    name, _, _messy = doc_parts(d['company'], d['type'])
    return norm_name(name) or d['company_norm']


def _display_name(name):
    """SEBI names are often ALL CAPS; title-case those for readability."""
    name = _clean(name)
    return name.title() if name.isupper() else name


def _real(value):
    """True for a meaningful analyst/decision value (not a placeholder)."""
    return _clean(value).lower() not in _PLACEHOLDERS


def _http(url):
    url = (url or '').strip()
    return url if _HTTP_RE.match(url) else None


def _iso(d):
    return d.isoformat() if d else None


def _ist_now():
    return datetime.now(timezone.utc) + timedelta(hours=5, minutes=30)


def _roman(n):
    return _TO_ROMAN.get(n, str(n)) if n else ''


# ── Document classification ─────────────────────────────────────────────────

def _number_after(text_, keyword_re):
    m = re.search(keyword_re + r'\s*[-–]?\s*' + _NUM_TOKEN, text_)
    if not m:
        return None
    tok = m.group(1).upper()
    return _ROMAN.get(tok) or (int(tok) if tok.isdigit() else None)


def _kind_from_text(t, scraper_type):
    """Classify one upper-cased, tag-free text (name suffix or link slug).
    Returns a dict or None when the text carries no recognisable keyword."""
    def has(pat):
        return re.search(pat, t) is not None

    is_udrhp = has(r'\bU\s?-?\s?DRHP\b') or has(r'\bUPDATED\s+(DRAFT|DRHP)\b')
    is_drhp = has(r'\bDRHP\b') or has(r'\bDRAFT\s+RED\s+HERRING\b')
    is_rhp = has(r'\bRHP\b') or has(r'\bRED\s+HERRING\b') or has(r'\bPROSPECTUS\b')
    is_corr = has(r'\bCORRIGEND(?:UM|A)\b')
    is_add = has(r'\bADDEND(?:UM|A)\b')

    if is_udrhp:
        parent = 'UDRHP'
    elif is_drhp or has(r'\bDRAFT\b'):
        parent = 'DRHP'
    elif is_rhp:
        parent = 'RHP'
    else:
        parent = 'RHP' if (scraper_type or '').upper() == 'RHP' else 'DRHP'

    if is_corr and has(r'\bCORRIGEND(?:UM|A)\s+TO\s+(?:THE\s+)?ADDEND'):
        return dict(kind='corrigendum', label='Corrigendum to Addendum', parent=parent)
    if is_corr and is_add:
        return dict(kind='addendum', label=f'Addendum cum Corrigendum to {parent}', parent=parent)
    if is_corr:
        return dict(kind='corrigendum', label=f'Corrigendum to {parent}', parent=parent)
    if is_add:
        n = _number_after(t, r'\bADDEND(?:UM|A)')
        label = f'Addendum {_roman(n)}'.strip() if n else 'Addendum'
        return dict(kind='addendum', label=f'{label} to {parent}', parent=parent, number=n)
    if is_udrhp:
        n = _number_after(t, r'\bU\s?-?\s?DRHP') or _number_after(t, r'\bUPDATED\s+(?:DRAFT\s+RED\s+HERRING\s+PROSPECTUS|DRHP)')
        return dict(kind='udrhp', label=f'UDRHP-{_roman(n)}' if n else 'UDRHP', number=n)
    if has(r'\bABRIDGED\b'):
        return dict(kind='abridged', label='Draft Abridged Prospectus', parent='DRHP')
    if is_drhp:
        return dict(kind='drhp', label='DRHP')
    if is_rhp:
        return dict(kind='rhp', label='Prospectus' if (not has(r'\bRHP\b') and has(r'\bPROSPECTUS\b')
                                                       and not has(r'\bRED\s+HERRING\b')) else 'RHP')
    return None


def classify_doc(company, link, scraper_type):
    """Classify a company_reports row.

    Passes: the name suffix after ' - ', then the SEBI link slug, then the
    page the scraper found it on ('DRHP' or 'RHP').
    Returns {'kind', 'label', 'is_stage', ...}."""
    _, suffix, _swapped = doc_parts(company, scraper_type)
    probes = [suffix.upper()]
    if link:
        slug = link.rstrip('/').rsplit('/', 1)[-1]
        slug = re.sub(r'_\d+\.html?$', '', slug, flags=re.I)  # drop the SEBI id
        probes.append(re.sub(r'[-_]+', ' ', slug).upper())
    for probe in probes:
        if probe:
            found = _kind_from_text(probe, scraper_type)
            if found:
                break
    else:
        found = None
    if found is None:
        kind = 'rhp' if (scraper_type or '').upper() == 'RHP' else 'drhp'
        found = dict(kind=kind, label=kind.upper())
    found['is_stage'] = found['kind'] in STAGE_KINDS
    found['raw'] = suffix
    return found


# ── Loading ─────────────────────────────────────────────────────────────────

def _load(db):
    pipeline = db.execute(text("""
        SELECT source_id, segment, company, company_norm, offer_type, sale_type,
               drhp_filing_date, approval_date, issue_size, exchange,
               lead_manager, industry, ipo_name, ipo_url,
               first_seen, last_updated, approval_seen_at
        FROM ipo.ipo_pipeline
    """)).mappings().all()
    docs = db.execute(text("""
        SELECT id, report_date, company, company_norm, link, type,
               analyst, research_pdf, admin_decision, admin_comment,
               analyst_view, analyst_decision, ipo_released_status
        FROM ipo.company_reports
        WHERE type IN ('DRHP', 'RHP')  -- RHP documents feed the stepper/timeline only;
                                        -- the Admin Panel and My IPO lists still hide RHP rows
          AND company_norm IS NOT NULL AND company_norm <> ''
        ORDER BY report_date NULLS LAST, id
    """)).mappings().all()
    return pipeline, docs


# ── Per-company assembly ────────────────────────────────────────────────────

def _pipeline_events(p, feed_max, today):
    """Stage events contributed by one Chittorgarh row."""
    events = []
    approved = p['approval_date'] is not None
    if p['drhp_filing_date']:
        events.append(dict(date=p['drhp_filing_date'], kind='drhp', stage='drhp',
                           label='DRHP filed', source='chittorgarh', url=p['ipo_url']))
    if approved:
        label = 'SEBI approved' if p['segment'] == 'mainboard' else 'Exchange approved'
        events.append(dict(date=p['approval_date'], kind='approved', stage='approved',
                           label=label, source='chittorgarh', url=p['ipo_url']))
    left = feed_max is not None and p['last_updated'] < feed_max - _LEFT_FEED_GRACE
    if left:
        events.append(dict(date=p['last_updated'].date(), kind='issue', stage='issue',
                           label='Issue announced' if approved else 'Left pipeline',
                           source='chittorgarh', url=p['ipo_url'],
                           note='Dropped out of the Chittorgarh DRHP-filed report'))
    return events, left


def _doc_events(docs):
    events = []
    for d in docs:
        if not d['report_date']:
            continue
        c = classify_doc(d['company'], d['link'], d['type'])
        kind = c['kind']
        if kind == 'drhp':
            label = 'DRHP published on SEBI'
        elif kind in ('udrhp', 'rhp'):
            label = f"{c['label']} filed"
        else:
            label = c['label']
        events.append(dict(date=d['report_date'], kind=kind,
                           stage=kind if c['is_stage'] else None,
                           label=label, doc_label=c['label'], parent=c.get('parent'),
                           source='sebi', url=_http(d['link']), raw=c['raw']))
    # SEBI often lists the same document twice (plain title + title carrying
    # the abridged-prospectus link). Collapse same-day duplicates, preferring
    # the copy that has a link.
    events.sort(key=lambda e: (e['date'], e['kind'], e['url'] is None))
    seen, deduped = set(), []
    for e in events:
        k = (e['date'], e['kind'], e['label'])
        if k in seen:
            continue
        seen.add(k)
        deduped.append(e)
    return deduped


def _stage_dates(events):
    """Representative date per stage: earliest DRHP/RHP, latest UDRHP."""
    out = {}
    for e in events:
        st = e.get('stage')
        if not st:
            continue
        cur = out.get(st)
        if cur is None:
            out[st] = e
        elif st == 'udrhp' and e['date'] > cur['date']:
            out[st] = e
        elif st in ('drhp', 'rhp', 'issue') and e['date'] < cur['date']:
            out[st] = e
    return out


def _released(value) -> bool:
    """ipo_released_status is free text ('true'/'false'/...); True only for an explicit yes."""
    return str(value or '').strip().lower() not in ('', 'false', '0', 'no', 'off', 'none', 'null')


def _pick(docs_desc, field):
    for d in docs_desc:
        if _real(d[field]):
            return _clean(d[field])
    return None


def _build_row(key, prows, docs, feed_max, initial_load, today):
    # Primary pipeline row = the most recent attempt (NULL DRHP date = the
    # newest, a confidential pre-filing). Others become previous_attempts.
    prows = sorted(prows, key=lambda p: (p['drhp_filing_date'] is not None,
                                         p['drhp_filing_date'] or today), reverse=True)
    primary = prows[0] if prows else None
    previous = prows[1:]

    events = []
    left_feed = False
    if primary:
        events, left_feed = _pipeline_events(primary, feed_max, today)
    # SEBI documents. Skip the SEBI "DRHP published" stage event when
    # Chittorgarh already gave us the filing date (SEBI lists ~6 days later),
    # but keep it in the timeline as an informational event.
    doc_events = _doc_events(docs)
    has_pipeline_drhp = any(e['kind'] == 'drhp' for e in events)
    for e in doc_events:
        if e['kind'] == 'drhp' and has_pipeline_drhp:
            e = dict(e, stage=None)
        events.append(e)
    events.sort(key=lambda e: (e['date'], 0 if e.get('stage') else 1, STAGE_RANK.get(e.get('stage'), 0)))

    stage_dates = _stage_dates(events)
    stage_events = [e for e in events if e.get('stage')]
    segment_label = (primary or {}).get('segment', 'mainboard')

    inferred = None
    if stage_events:
        cur = max(stage_events, key=lambda e: (e['date'], STAGE_RANK[e['stage']]))
        status = dict(stage=cur['stage'], date=_iso(cur['date']), label='DRHP filed')
        if cur['stage'] == 'approved':
            status['label'] = 'SEBI Approved' if segment_label == 'mainboard' else 'Approved'
        elif cur['stage'] == 'udrhp':
            status['label'] = f"{cur.get('doc_label', 'UDRHP')} filed"
        elif cur['stage'] == 'rhp':
            status['label'] = f"{cur.get('doc_label', 'RHP')} filed"
        elif cur['stage'] == 'issue':
            if cur['label'] == 'Left pipeline':
                status['stage'] = 'left'
            status['label'] = cur['label']
        days_in_stage = (today - cur['date']).days
    else:
        # Only amendments on record (the parent document predates the
        # scraper): infer the stage from the latest amendment's parent.
        amendments = [e for e in events if e['kind'] in AMENDMENT_KINDS and e.get('parent')]
        if amendments:
            last = max(amendments, key=lambda e: e['date'])
            inferred = {'UDRHP': 'udrhp', 'RHP': 'rhp'}.get(last['parent'], 'drhp')
            status = dict(stage=inferred, date=_iso(last['date']),
                          label=f"{last['parent'] if last['parent'] in ('UDRHP', 'RHP') else 'DRHP'} (amended)")
            days_in_stage = (today - last['date']).days
        elif primary:
            status = dict(stage='prefiling', label='Pre-filing', date=None)
            days_in_stage = (today - primary['first_seen'].date()).days
        else:
            status = dict(stage='unknown', label='Unknown', date=None)
            days_in_stage = None

    # Stepper: done = dated event; approval implied by a later-stage filing.
    later_than_approval = any(k in stage_dates for k in ('udrhp', 'rhp')) or inferred in ('udrhp', 'rhp')
    stages = []
    for k, lbl in STAGES:
        e = stage_dates.get(k)
        implied = e is None and ((k == 'approved' and later_than_approval) or k == inferred)
        stages.append(dict(stage=k, label=lbl, done=e is not None, implied=implied,
                           date=_iso(e['date']) if e else None,
                           current=(status['stage'] == k or (status['stage'] == 'left' and k == 'issue'))))

    docs_desc = sorted(docs, key=lambda d: (d['report_date'] or today, d['id']), reverse=True)
    latest_doc = None
    sebi_docs = [e for e in events if e['source'] == 'sebi']
    if sebi_docs:
        ld = sebi_docs[-1]
        latest_doc = dict(label=ld.get('doc_label') or ld['label'], date=_iso(ld['date']), url=ld['url'])

    drhp_date = stage_dates.get('drhp', {}).get('date')
    last_event_date = max((e['date'] for e in events), default=None)
    if primary and last_event_date is None:
        last_event_date = primary['first_seen'].date()

    if primary:
        name = _clean(primary['company'])
    else:
        name = _display_name(doc_parts(docs_desc[0]['company'], docs_desc[0]['type'])[0]) if docs_desc else key

    is_new = bool(primary and initial_load and primary['first_seen'] > initial_load + timedelta(days=1)
                  and (today - primary['first_seen'].date()).days <= _NEW_WINDOW_DAYS)
    newly_approved = bool(primary and primary['approval_seen_at'] and initial_load
                          and primary['approval_seen_at'] > initial_load + timedelta(days=1)
                          and (today - primary['approval_seen_at'].date()).days <= _NEW_WINDOW_DAYS)

    return {
        'key': key,
        'company': name,
        'segment': ('SME' if primary['segment'] == 'sme' else 'Mainboard') if primary else 'Mainboard',
        'in_pipeline': primary is not None,
        'left_feed': left_feed,
        'industry': primary['industry'] if primary else None,
        'lead_manager': primary['lead_manager'] if primary else None,
        'issue_size': primary['issue_size'] if primary else None,
        'sale_type': primary['sale_type'] if primary else None,
        'offer_type': primary['offer_type'] if primary else None,
        'exchange': primary['exchange'] if primary else None,
        'chittorgarh_url': primary['ipo_url'] if primary else None,
        'drhp_date': _iso(drhp_date),
        'approval_date': _iso(stage_dates['approved']['date']) if 'approved' in stage_dates else None,
        'udrhp_date': _iso(stage_dates['udrhp']['date']) if 'udrhp' in stage_dates else None,
        'rhp_date': _iso(stage_dates['rhp']['date']) if 'rhp' in stage_dates else None,
        'issue_date': _iso(stage_dates['issue']['date']) if 'issue' in stage_dates else None,
        'status': status,
        'stages': stages,
        'events': [dict(date=_iso(e['date']), kind=e['kind'], stage=e.get('stage'), label=e['label'],
                        source=e['source'], url=e.get('url'), note=e.get('note')) for e in events],
        'latest_doc': latest_doc,
        'amendments': sum(1 for e in events if e['kind'] in AMENDMENT_KINDS),
        'doc_count': len(sebi_docs),
        'last_event_date': _iso(last_event_date),
        'days_since_drhp': (today - drhp_date).days if drhp_date else None,
        'days_in_stage': days_in_stage,
        'is_new': is_new,
        'newly_approved': newly_approved,
        'is_stale': bool(last_event_date and (today - last_event_date).days > _STALE_DAYS),
        'analyst': _pick(docs_desc, 'analyst'),
        'admin_decision': _pick(docs_desc, 'admin_decision'),
        'analyst_decision': _pick(docs_desc, 'analyst_decision'),
        'analyst_view': _pick(docs_desc, 'analyst_view'),
        'admin_comment': _pick(docs_desc, 'admin_comment'),
        # Marked "IPO Released" on the Admin Panel (the pre-SEBI-feed way of recording a listing).
        'listed': any(_released(d['ipo_released_status']) for d in docs),
        'research_pdf': next((_http(d['research_pdf']) for d in docs_desc if _http(d['research_pdf'])), None),
        'previous_attempts': [dict(segment='SME' if p['segment'] == 'sme' else 'Mainboard',
                                   drhp_date=_iso(p['drhp_filing_date']),
                                   approval_date=_iso(p['approval_date']),
                                   url=p['ipo_url']) for p in previous],
    }


# ── Public API ──────────────────────────────────────────────────────────────

def status_payload():
    """{'data': [row, ...], 'meta': {...}} for /ipo/api/status."""
    db = get_session()
    try:
        pipeline, docs = _load(db)
    finally:
        db.close()

    today = _ist_now().date()
    feed_max = max((p['last_updated'] for p in pipeline), default=None)
    initial_load = min((p['first_seen'] for p in pipeline), default=None)

    by_key_p = defaultdict(list)
    for p in pipeline:
        by_key_p[p['company_norm']].append(p)
    by_key_d = defaultdict(list)
    for d in docs:
        by_key_d[_doc_key(d)].append(d)

    rows = [_build_row(k, by_key_p.get(k, []), by_key_d.get(k, []), feed_max, initial_load, today)
            for k in set(by_key_p) | set(by_key_d)]
    rows.sort(key=lambda r: (r['last_event_date'] or '', r['company']), reverse=True)

    # Two-pager (IPO agent) status per company, when the agent is enabled.
    try:
        from modules.ipo.agent import config as _agent_cfg
        if _agent_cfg.ENABLED:
            from modules.ipo.agent.repository import latest_by_company
            by_company = latest_by_company()
            for r in rows:
                tp = by_company.get(r['key'])
                r['two_pager'] = ({k: tp.get(k) for k in ('filing_id', 'filing_status', 'two_pager_id', 'version',
                                                          'tp_status', 'display_status', 'display_label',
                                                          'moat_verdict', 'action_verdict', 'confidence',
                                                          'generated_at', 'attempts', 'last_error', 'reviewed_by')}
                                  if tp else None)
        else:
            for r in rows:
                r['two_pager'] = None
    except Exception as _e:  # noqa: BLE001
        logging.getLogger(__name__).warning(f'two-pager status join skipped: {_e}')
        for r in rows:
            r.setdefault('two_pager', None)

    return {
        'data': rows,
        'meta': {
            'generated_at': _ist_now().strftime('%Y-%m-%d %H:%M IST'),
            'feed_last_run': (feed_max + timedelta(hours=5, minutes=30)).strftime('%Y-%m-%d %H:%M IST') if feed_max else None,
            'pipeline_rows': len(pipeline),
            'doc_rows': len(docs),
            'companies': len(rows),
            'stages': [dict(stage=k, label=l) for k, l in STAGES],
        },
    }
