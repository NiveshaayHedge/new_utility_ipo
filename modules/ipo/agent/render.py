"""Brief JSON -> two-page A4 PDF (visual) + markdown.

Page 1 'The business': what it does, revenue mix as bars, plants with
utilisation bars, customer concentration as grouped bars, the market-position
claims table, competitors. Page 2 'The numbers and the offer': KPI tiles with
three-year mini bars, a revenue/margin chart, margin moves with arrows,
ownership and offer as stacked bars, a rating timeline, three risk callouts,
legal/RPT and status, then the screen verdict box. A 13-test traffic-light
strip sits in the header. Charts fall back to compact tables when the numbers
do not parse. Text shrinks (compact factor) before any content is cut."""
from __future__ import annotations

import io
import re
import threading as _threading
from datetime import datetime, timedelta, timezone
from xml.sax.saxutils import escape

from reportlab.graphics.shapes import Circle, Drawing, Line, Polygon, Rect, String
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import (BaseDocTemplate, Frame, KeepTogether, PageBreak, PageTemplate, Paragraph, Spacer,
                                Table, TableStyle)

from modules.ipo.agent import prompts
from modules.ipo.agent.schemas import SECTION_LABELS

# ── Palette ─────────────────────────────────────────────────────────────────
NAVY = colors.HexColor('#1e3a5f')
NAVY_L = colors.HexColor('#c7d2e3')
GREEN = colors.HexColor('#22913f')
GREEN_DK = colors.HexColor('#0d3d21')
GREEN_L = colors.HexColor('#dcfce7')
AMBER = colors.HexColor('#b45309')
AMBER_L = colors.HexColor('#fef3c7')
RED = colors.HexColor('#be123c')
RED_L = colors.HexColor('#ffe4e6')
BLUE = colors.HexColor('#1d4ed8')
GREY = colors.HexColor('#64748b')
GREY_L = colors.HexColor('#94a3b8')
LIGHT = colors.HexColor('#f1f5f9')
RULE = colors.HexColor('#e2e8f0')
INK = colors.HexColor('#0f172a')
WHITE = colors.white
VERDICT_COLORS = {'TOP PRIORITY': '#0d3d21', 'HIGH PRIORITY': '#1f7a42', 'STRONG FIT': '#22913f',
                  'Second tier': '#1d4ed8', 'NEEDS REVIEW': '#b45309', 'Skip': '#be123c', 'AVOID': '#7f1d1d'}
MOAT_COLORS = {'High': '#0d3d21', 'Medium': '#1f7a42', 'Low': '#be123c', 'Unclear': '#b45309'}
HOLDER_COLORS = [('promoter', NAVY), ('promoter group', colors.HexColor('#3b5b8a')), ('pe/vc', GREEN),
                 ('institutional', BLUE), ('other', GREY_L)]
TEST_NAMES = {1: 'unique', 2: 'niche share', 3: 'share pays', 4: 'growth', 5: 'whose number',
              6: 'unproven', 7: 'ratings', 8: 'period', 9: 'margin trap', 10: 'offer money',
              11: 'concentration', 12: 'clock', 13: 'confidential'}

# ── Text styles (scaled in compact mode) ───────────────────────────────────
_BODY = ParagraphStyle('body', fontName='Helvetica', fontSize=7.2, leading=8.8, textColor=INK, alignment=TA_LEFT)
_SMALL = ParagraphStyle('small', parent=_BODY, fontSize=6.5, leading=7.8)
_CELL = ParagraphStyle('cell', parent=_BODY, fontSize=6.5, leading=7.7)
_CELL_B = ParagraphStyle('cellb', parent=_CELL, fontName='Helvetica-Bold')
_NOTE = ParagraphStyle('note', parent=_BODY, fontSize=6.5, leading=8.0, textColor=GREY)
_H = ParagraphStyle('h', fontName='Helvetica-Bold', fontSize=7.9, leading=9.3, textColor=NAVY, spaceBefore=2.2, spaceAfter=1.2)
_TITLE = ParagraphStyle('title', fontName='Helvetica-Bold', fontSize=13.5, leading=16, textColor=INK)
_SUB = ParagraphStyle('sub', fontName='Helvetica-Oblique', fontSize=7.4, leading=9.2, textColor=GREY)
_KICKER = ParagraphStyle('kicker', fontName='Helvetica-Bold', fontSize=6.0, leading=7.4, textColor=GREY)
_PILL = ParagraphStyle('pill', fontName='Helvetica-Bold', fontSize=6.5, leading=8, textColor=WHITE, alignment=TA_RIGHT)
_PAGEHEAD = ParagraphStyle('pagehead', fontName='Helvetica-Bold', fontSize=8.4, leading=10.3, textColor=WHITE)
_CALL_H = ParagraphStyle('callh', fontName='Helvetica-Bold', fontSize=6.6, leading=8, textColor=NAVY)
_CALL = ParagraphStyle('call', parent=_BODY, fontSize=6.7, leading=8.2)

_STYLE_LOCK = _threading.Lock()
_SCALABLE = (_BODY, _SMALL, _CELL, _CELL_B, _NOTE, _H, _SUB, _CALL, _CALL_H)
_BASE_SIZES = {id(st): (st.fontSize, st.leading) for st in _SCALABLE}
_K = 1.0  # chart scale, set by the compact context


class _scaled:
    def __init__(self, factor: float):
        self.factor = factor

    def __enter__(self):
        global _K
        _STYLE_LOCK.acquire()
        _K = self.factor
        for st in _SCALABLE:
            fs, ld = _BASE_SIZES[id(st)]
            st.fontSize, st.leading = round(fs * self.factor, 2), round(ld * self.factor, 2)
        return self

    def __exit__(self, *exc):
        global _K
        for st in _SCALABLE:
            st.fontSize, st.leading = _BASE_SIZES[id(st)]
        _K = 1.0
        _STYLE_LOCK.release()
        return False


# ── Small helpers ───────────────────────────────────────────────────────────

def _clean(s) -> str:
    s = str(s if s is not None else '')
    s = (s.replace('₹', 'Rs ').replace('‑', '-').replace('→', '->').replace('•', '-')
         .replace('≠', '!=').replace('▲', '^').replace('▼', 'v'))
    s = s.replace('[\u25cf]', 'n/d').replace('[\u2022]', 'n/d')
    return s.encode('cp1252', 'ignore').decode('cp1252')


def _p(text, style=_BODY):
    return Paragraph(escape(_clean(text)).replace('\n', '<br/>'), style)


def _rich(markup, style=_BODY):
    """Paragraph with trusted inline markup (<b>, <font>)."""
    return Paragraph(_clean(markup).replace('\n', '<br/>'), style)


def _num(v) -> float | None:
    """'Rs 521.53 crore' / '36.83%' / '+404 bps' / '1,744.90' -> float. None if no number."""
    s = str(v or '')
    if not s or re.search(r'not disclosed|n\.a\.|^\s*-\s*$|\[.\]', s, re.I):
        return None
    if re.search(r'shares', s, re.I) and not re.search(r'%', s):
        return None
    s = s.replace(',', '')
    m = re.search(r'[-+]?\d+(?:\.\d+)?', s)
    if not m:
        return None
    try:
        val = float(m.group())
    except ValueError:
        return None
    if re.search(r'\blakh', s, re.I):
        val = val / 100.0
    elif re.search(r'\bmillion|\bmn\b', s, re.I) and not re.search(r'crore|\bcr\b', s, re.I):
        val = val / 10.0
    return val


def _fmt_num(v: float | None, kind: str = 'cr') -> str:
    if v is None:
        return '—'
    if kind == 'pct':
        return f'{v:.1f}%'
    if kind == 'ratio':
        return f'{v:.2f}x'
    if kind == 'days':
        return f'{v:.0f}d'
    if abs(v) >= 1000:
        return f'{v:,.0f}'
    return f'{v:,.1f}'


def _short_year(y: str) -> str:
    s = str(y or '')
    m = re.search(r'(?:FY|Fiscal)\s*(\d{2,4})', s, re.I)
    if m:
        yy = m.group(1)[-2:]
        return f'FY{yy}'
    m = re.search(r'(\d{1,2})\s*months?.*?(\d{4})', s, re.I)
    if m:
        return f'{m.group(1)}M {m.group(2)[-2:]}'
    return s[:12]


def _parse_date(s: str):
    s = str(s or '').strip()
    for fmt in ('%Y-%m-%d', '%B %d, %Y', '%d %B %Y', '%b %d, %Y', '%d %b %Y', '%d-%b-%Y', '%B %Y', '%b %Y'):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    m = re.search(r'(20\d\d)', s)
    return datetime(int(m.group(1)), 6, 30) if m else None


def _fmt_date(s) -> str:
    try:
        return datetime.fromisoformat(str(s)).strftime('%d %b %Y')
    except Exception:  # noqa: BLE001
        return str(s or '')


def _dstr(d, x, y, text, size=6.0, color=INK, anchor='start', bold=False):
    d.add(String(x, y, _clean(text), fontName='Helvetica-Bold' if bold else 'Helvetica', fontSize=size * _K,
                 fillColor=color, textAnchor=anchor))


def _cells(rows, style=_CELL):
    return [[c if not isinstance(c, str) else _p(c, style) for c in r] for r in rows]


def _table(header, rows, widths, zebra=True):
    data = [[_p(h, _CELL_B) for h in header]] + _cells(rows)
    t = Table(data, colWidths=widths, repeatRows=1, hAlign='LEFT')
    st = [('BACKGROUND', (0, 0), (-1, 0), LIGHT), ('LINEBELOW', (0, 0), (-1, 0), 0.5, RULE),
          ('LINEBELOW', (0, 1), (-1, -1), 0.25, RULE), ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
          ('TOPPADDING', (0, 0), (-1, -1), 1.0), ('BOTTOMPADDING', (0, 0), (-1, -1), 1.2),
          ('LEFTPADDING', (0, 0), (-1, -1), 2.0), ('RIGHTPADDING', (0, 0), (-1, -1), 2.0)]
    t.setStyle(TableStyle(st))
    return t


def _section(num, title, flow, derived=False):
    mark = ' †' if derived else ''
    head = Paragraph(f"<font color='#94a3b8'>{num}</font>&nbsp;&nbsp;{escape(_clean(title))}{mark}", _H)
    return [head] + list(flow) + [Spacer(1, 1.0 * mm)]


def _sources(rows, extra=''):
    pages, others = set(), []
    for src in [(r.get('source') or '').strip() for r in rows or []] + ([extra] if extra else []):
        if not src:
            continue
        if re.search(r'DRHP|\bp\.', src, re.I):
            for m in re.finditer(r'\b(\d{1,4})(?:\s*[-–]\s*(\d{1,4}))?', src.split('DRHP')[-1] if 'DRHP' in src else src):
                a, b = int(m.group(1)), int(m.group(2)) if m.group(2) else None
                if b and 0 < b - a <= 40:
                    pages.update(range(a, b + 1))
                else:
                    pages.add(a)
        elif src not in others:
            others.append(src)
    out, run = [], []
    for n in sorted(pages):
        if run and n == run[-1] + 1:
            run.append(n)
        else:
            if run:
                out.append(f'{run[0]}-{run[-1]}' if len(run) > 1 else str(run[0]))
            run = [n]
    if run:
        out.append(f'{run[0]}-{run[-1]}' if len(run) > 1 else str(run[0]))
    parts = (['DRHP p.' + ', '.join(out)] if out else []) + others
    return [_p('Sources: ' + '; '.join(parts), _NOTE)] if parts else []


def _two_col(left_flow, right_flow, width, split=0.5, gap=4 * mm):
    lw = (width - gap) * split
    rw = width - gap - lw
    t = Table([[left_flow, right_flow]], colWidths=[lw + gap / 2, rw + gap / 2], hAlign='LEFT')
    t.setStyle(TableStyle([('VALIGN', (0, 0), (-1, -1), 'TOP'), ('LEFTPADDING', (0, 0), (0, 0), 0),
                           ('RIGHTPADDING', (0, 0), (0, 0), gap / 2), ('LEFTPADDING', (1, 0), (1, 0), gap / 2),
                           ('RIGHTPADDING', (1, 0), (1, 0), 0), ('TOPPADDING', (0, 0), (-1, -1), 0),
                           ('BOTTOMPADDING', (0, 0), (-1, -1), 0)]))
    return t


def _band(text, right, width):
    t = Table([[Paragraph(escape(text), _PAGEHEAD),
                Paragraph(escape(right), ParagraphStyle('r', parent=_PAGEHEAD, alignment=TA_RIGHT, fontName='Helvetica', fontSize=6.6))]],
              colWidths=[width * 0.6, width * 0.4], hAlign='LEFT')
    t.setStyle(TableStyle([('BACKGROUND', (0, 0), (-1, -1), NAVY), ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                           ('TOPPADDING', (0, 0), (-1, -1), 2.2), ('BOTTOMPADDING', (0, 0), (-1, -1), 2.6),
                           ('LEFTPADDING', (0, 0), (-1, -1), 5), ('RIGHTPADDING', (0, 0), (-1, -1), 5)]))
    return t


def _callout(title, body, width, bg=LIGHT, border=RULE, title_color=NAVY):
    t = Table([[[_rich(f"<font color='{title_color.hexval() if hasattr(title_color, 'hexval') else '#1e3a5f'}'><b>{escape(_clean(title))}</b></font>", _CALL_H),
                 _p(body, _CALL)]]], colWidths=[width], hAlign='LEFT')
    t.setStyle(TableStyle([('BACKGROUND', (0, 0), (-1, -1), bg), ('BOX', (0, 0), (-1, -1), 0.5, border),
                           ('TOPPADDING', (0, 0), (-1, -1), 3), ('BOTTOMPADDING', (0, 0), (-1, -1), 3.5),
                           ('LEFTPADDING', (0, 0), (-1, -1), 5), ('RIGHTPADDING', (0, 0), (-1, -1), 5)]))
    return t


def _chips(items, color=LIGHT, text_color=INK):
    """Inline chips as a wrapped paragraph."""
    if not items:
        return None
    hexc = color.hexval()[2:] if hasattr(color, 'hexval') else 'f1f5f9'
    hext = text_color.hexval()[2:] if hasattr(text_color, 'hexval') else '0f172a'
    parts = [f"<font backColor='#{hexc}' color='#{hext}'>&nbsp;{escape(_clean(i))}&nbsp;</font>" for i in items]
    return Paragraph('&nbsp; '.join(parts), _SMALL)


# ── Charts ──────────────────────────────────────────────────────────────────

def chart_hbars(rows, years, width, row_h=7.2 * mm, label_w=None):
    """Grouped horizontal bars: per row two bars (prev light, latest navy), % labels.
    rows: [(label, prev_pct, latest_pct, latest_abs_text)]"""
    rows = [r for r in rows if r[2] is not None or r[1] is not None][:7]
    if not rows:
        return None
    row_h *= _K
    label_w = label_w or width * 0.36
    h = row_h * len(rows) + 5 * mm
    d = Drawing(width, h)
    maxv = max([v for r in rows for v in (r[1], r[2]) if v is not None] + [1.0])
    bar_x0 = label_w
    bar_w = width - label_w - 28 * mm
    y = h - 4 * mm
    for label, prev, latest, abs_text in rows:
        y -= row_h
        _dstr(d, 0, y + row_h * 0.42, label[:34], 6.2, INK)
        if prev is not None:
            d.add(Rect(bar_x0, y + row_h * 0.55, bar_w * prev / maxv, row_h * 0.26, fillColor=NAVY_L, strokeColor=None))
            _dstr(d, bar_x0 + bar_w * prev / maxv + 1.5, y + row_h * 0.6, f'{prev:.1f}%', 5.4, GREY)
        if latest is not None:
            d.add(Rect(bar_x0, y + row_h * 0.2, bar_w * latest / maxv, row_h * 0.3, fillColor=NAVY, strokeColor=None))
            _dstr(d, bar_x0 + bar_w * latest / maxv + 1.5, y + row_h * 0.26, f'{latest:.1f}%' + (f'  ·  Rs {abs_text} cr' if abs_text else ''), 5.6, INK, bold=True)
    # legend
    ly = h - 2.6 * mm
    d.add(Rect(bar_x0, ly, 4 * mm, 1.6 * mm, fillColor=NAVY_L, strokeColor=None))
    _dstr(d, bar_x0 + 5 * mm, ly, _short_year(years[0]) if years else 'prev', 5.4, GREY)
    d.add(Rect(bar_x0 + 18 * mm, ly, 4 * mm, 1.6 * mm, fillColor=NAVY, strokeColor=None))
    _dstr(d, bar_x0 + 23 * mm, ly, _short_year(years[1]) if len(years) > 1 else 'latest', 5.4, GREY)
    return d


def chart_grouped_vbars(cats, series, width, height=30 * mm, fmt='pct'):
    """cats: year labels; series: [(name, [values], color)]. Values printed above bars."""
    height *= _K
    series = [(n, v, c) for n, v, c in series if any(x is not None for x in v)]
    if not cats or not series:
        return None
    d = Drawing(width, height)
    pad_l, pad_b, pad_t = 2 * mm, 7 * mm, 6 * mm
    plot_w, plot_h = width - pad_l - 2 * mm, height - pad_b - pad_t
    maxv = max([x for _, v, _ in series for x in v if x is not None] + [1.0]) * 1.15
    n_cat, n_ser = len(cats), len(series)
    group_w = plot_w / n_cat
    bar_w = min(7 * mm, group_w * 0.7 / n_ser)
    d.add(Line(pad_l, pad_b, pad_l + plot_w, pad_b, strokeColor=RULE, strokeWidth=0.5))
    for ci, cat in enumerate(cats):
        gx = pad_l + ci * group_w + (group_w - bar_w * n_ser) / 2
        _dstr(d, pad_l + ci * group_w + group_w / 2, pad_b - 3.2 * mm, _short_year(cat), 5.8, GREY, 'middle')
        for si, (name, vals, color) in enumerate(series):
            v = vals[ci] if ci < len(vals) else None
            if v is None:
                continue
            bh = plot_h * v / maxv
            d.add(Rect(gx + si * bar_w, pad_b, bar_w * 0.86, bh, fillColor=color, strokeColor=None))
            _dstr(d, gx + si * bar_w + bar_w * 0.43, pad_b + bh + 1, _fmt_num(v, fmt), 5.2, INK, 'middle')
    lx = pad_l
    for name, _, color in series:
        d.add(Rect(lx, height - 3 * mm, 3.5 * mm, 1.6 * mm, fillColor=color, strokeColor=None))
        _dstr(d, lx + 4.5 * mm, height - 3 * mm, name, 5.4, GREY)
        lx += 4.5 * mm + len(name) * 1.35 * mm + 4 * mm
    return d


def chart_revenue(years, revenue, ebitda_m, pat_m, width, height=34 * mm):
    height *= _K
    pts = [(y, r) for y, r in zip(years, revenue) if r is not None]
    if len(pts) < 2:
        return None
    d = Drawing(width, height)
    pad_l, pad_b, pad_t = 2 * mm, 10 * mm, 6 * mm
    plot_w, plot_h = width - pad_l - 2 * mm, height - pad_b - pad_t
    maxv = max(r for _, r in pts) * 1.12
    n = len(years)
    slot = plot_w / n
    bar_w = min(16 * mm, slot * 0.55)
    d.add(Line(pad_l, pad_b, pad_l + plot_w, pad_b, strokeColor=RULE, strokeWidth=0.5))
    for i, y in enumerate(years):
        r = revenue[i] if i < len(revenue) else None
        cx = pad_l + i * slot + slot / 2
        _dstr(d, cx, pad_b - 3.3 * mm, _short_year(y), 6.0, INK, 'middle', bold=True)
        em = ebitda_m[i] if i < len(ebitda_m) else None
        pm = pat_m[i] if i < len(pat_m) else None
        sub = '  '.join(x for x in [f'EBITDA {em:.1f}%' if em is not None else '', f'PAT {pm:.1f}%' if pm is not None else ''] if x)
        _dstr(d, cx, pad_b - 6.6 * mm, sub, 5.2, GREY, 'middle')
        if r is None:
            continue
        bh = plot_h * r / maxv
        d.add(Rect(cx - bar_w / 2, pad_b, bar_w, bh, fillColor=NAVY, strokeColor=None))
        _dstr(d, cx, pad_b + bh + 1.2, _fmt_num(r), 5.8, INK, 'middle', bold=True)
        if i > 0 and revenue[i - 1]:
            g = (r / revenue[i - 1] - 1) * 100
            _dstr(d, cx - slot / 2, pad_b + plot_h * 0.96, f'{g:+.0f}%', 5.4, GREEN if g >= 0 else RED, 'middle', bold=True)
    _dstr(d, pad_l, height - 2.5 * mm, 'Revenue from operations, Rs crore (growth between bars); margins under each year', 5.4, GREY)
    return d


def kpi_tile(label, years, values, kind, width, height=16 * mm, higher_better=True):
    height *= _K
    d = Drawing(width, height)
    d.add(Rect(0, 0, width, height, fillColor=WHITE, strokeColor=RULE, strokeWidth=0.5, rx=2, ry=2))
    _dstr(d, 2.5 * mm, height - 3.4 * mm, label, 5.6, GREY, bold=True)
    vals = [v for v in values]
    latest = next((v for v in reversed(vals) if v is not None), None)
    prev = None
    for v in reversed(vals[:-1]):
        if v is not None:
            prev = v
            break
    _dstr(d, 2.5 * mm, height - 8.4 * mm, _fmt_num(latest, kind), 9.4, INK, bold=True)
    if latest is not None and prev is not None:
        if kind == 'pct':
            delta, txt = latest - prev, f'{(latest - prev) * 100:+.0f} bps'
        elif kind == 'ratio':
            delta, txt = latest - prev, f'{latest - prev:+.2f}x'
        elif kind == 'days':
            delta, txt = latest - prev, f'{latest - prev:+.0f} d'
        else:
            delta = latest - prev
            txt = f'{(latest / prev - 1) * 100:+.0f}%' if prev else ''
        good = (delta >= 0) if higher_better else (delta <= 0)
        _dstr(d, width - 2.5 * mm, height - 8.2 * mm, ('^ ' if delta >= 0 else 'v ') + txt, 5.6, GREEN if good else RED, 'end', bold=True)
    # mini bars
    nums = [v for v in vals if v is not None]
    if nums:
        lo, hi = min(nums + [0]), max(nums + [0])   # zero baseline: bars show magnitude, not just spread
        rng = (hi - lo) or 1.0
        n = len(vals)
        bw = min(6 * mm, (width - 5 * mm) / max(n, 1) * 0.6)
        gap = (width - 5 * mm) / max(n, 1)
        base_y = 2.6 * mm
        mh = height - 10.0 * mm - base_y
        zero_y = base_y + mh * (0 - lo) / rng if lo < 0 else base_y
        for i, v in enumerate(vals):
            x = 2.5 * mm + i * gap + (gap - bw) / 2
            if v is None:
                continue
            top = base_y + mh * (v - lo) / rng
            y0, y1 = (zero_y, top) if v >= 0 else (top, zero_y)
            col = NAVY if i == n - 1 else NAVY_L
            if v < 0:
                col = RED if i == n - 1 else RED_L
            d.add(Rect(x, y0, bw, max(0.4, y1 - y0), fillColor=col, strokeColor=None))
            _dstr(d, x + bw / 2, base_y - 1.9 * mm, _short_year(years[i]) if i < len(years) else '', 4.4, GREY_L, 'middle')
    return d


def chart_stacked(parts, width, height=9 * mm, title=None):
    """parts: [(label, value, color)] -> one stacked horizontal bar with a legend."""
    height *= _K
    parts = [(l, v, c) for l, v, c in parts if v and v > 0]
    total = sum(v for _, v, _ in parts)
    if not parts or total <= 0:
        return None
    d = Drawing(width, height + (4 * mm if title else 0) + 4 * mm)
    y = 4 * mm
    if title:
        _dstr(d, 0, height + 5 * mm, title, 5.6, GREY, bold=True)
    x = 0
    for label, v, color in parts:
        w = width * v / total
        d.add(Rect(x, y, w, height * 0.55, fillColor=color, strokeColor=WHITE, strokeWidth=0.6))
        if w > 9 * mm:
            _dstr(d, x + w / 2, y + height * 0.18, f'{v / total * 100:.0f}%', 5.6, WHITE, 'middle', bold=True)
        x += w
    lx = 0
    for label, v, color in parts:
        d.add(Rect(lx, 0.6 * mm, 3 * mm, 1.6 * mm, fillColor=color, strokeColor=None))
        txt = f'{label} {v / total * 100:.0f}%'
        _dstr(d, lx + 4 * mm, 0.6 * mm, txt, 5.2, GREY)
        lx += 4 * mm + len(txt) * 1.25 * mm + 3 * mm
        if lx > width - 20 * mm:
            break
    return d


def chart_timeline(events, width, height=28 * mm):
    """events: [(datetime, label, color)] -> dots on a time axis with alternating labels."""
    height *= _K
    ev = sorted([e for e in events if e[0]], key=lambda e: e[0])[:8]
    if not ev:
        return None
    d = Drawing(width, height)
    t0, t1 = ev[0][0], ev[-1][0]
    span = max((t1 - t0).days, 1)
    x0, x1 = 6 * mm, width - 6 * mm
    ay = height / 2
    d.add(Line(x0, ay, x1, ay, strokeColor=GREY_L, strokeWidth=0.8))
    xs, last_x = [], -100
    for dt, _, _ in ev:
        x = x0 + (x1 - x0) * (dt - t0).days / span
        if x - last_x < 3.2 * mm:
            x = last_x + 3.2 * mm
        xs.append(x); last_x = x
    if xs and xs[-1] > x1:
        shift = xs[-1] - x1
        xs = [x - shift for x in xs]
    lanes = [(ay + 3.4 * mm, ay + 6.0 * mm), (ay - 6.2 * mm, ay - 3.6 * mm), (ay + 9.2 * mm, ay + 11.8 * mm)]
    for i, ((dt, label, color), x) in enumerate(zip(ev, xs)):
        d.add(Circle(x, ay, 2.0 * mm, fillColor=color, strokeColor=WHITE, strokeWidth=0.8))
        y_label, y_date = lanes[i % 3]
        anchor = 'end' if x > x0 + (x1 - x0) * 0.72 else ('start' if x < x0 + (x1 - x0) * 0.28 else 'middle')
        _dstr(d, x, y_date, dt.strftime('%b %Y'), 5.0, GREY, anchor)
        _dstr(d, x, y_label, label[:32], 5.3, INK, anchor, bold=True)
    return d


def chart_tests(findings, width, height=7.5 * mm):
    """13 squares coloured by flag, numbered; a compact scorecard of the screen."""
    height *= _K
    d = Drawing(width, height)
    flags = {int(f.get('test_id', 0)): (f.get('flag') or 'none') for f in findings or []}
    n = 13
    gap = 1.0 * mm
    sq = min((width - gap * (n - 1)) / n, 7 * mm)
    x = 0
    for i in range(1, n + 1):
        fl = flags.get(i, 'missing')
        col = {'red': RED, 'note': AMBER, 'none': GREEN}.get(fl, LIGHT)
        d.add(Rect(x, 0, sq, sq, fillColor=col, strokeColor=None, rx=1, ry=1))
        _dstr(d, x + sq / 2, sq * 0.3, str(i), 5.2, WHITE if fl in ('red', 'note', 'none') else GREY, 'middle', bold=True)
        x += sq + gap
    return d


def util_bar(pct_text, width=22 * mm, height=3.2 * mm):
    v = _num(pct_text)
    d = Drawing(width, height)
    d.add(Rect(0, 0.4 * mm, width * 0.62, height - 0.8 * mm, fillColor=LIGHT, strokeColor=None))
    if v is not None:
        v = max(0.0, min(100.0, v))
        col = GREEN if v >= 75 else (AMBER if v >= 50 else RED)
        d.add(Rect(0, 0.4 * mm, width * 0.62 * v / 100, height - 0.8 * mm, fillColor=col, strokeColor=None))
        _dstr(d, width * 0.62 + 1.5 * mm, 0.6 * mm, f'{v:.0f}%', 5.6, INK, bold=True)
    else:
        _dstr(d, width * 0.62 + 1.5 * mm, 0.6 * mm, 'n/d', 5.4, GREY)
    return d


# ── Meta ────────────────────────────────────────────────────────────────────

def meta_from_state(state: dict) -> dict:
    from sqlalchemy import text
    from database import get_session
    company, filing = state.get('company') or {}, state.get('filing') or {}
    gov = (state.get('extracts') or {}).get('governance') or {}
    pipe = company.get('pipeline') or {}
    db = get_session()
    try:
        version = db.execute(text('SELECT COALESCE(MAX(version),0)+1 FROM ipo.two_pagers WHERE filing_id=:f'),
                             {'f': filing.get('id')}).scalar() or 1
    finally:
        db.close()
    ist = datetime.now(timezone.utc) + timedelta(hours=5, minutes=30)
    return {
        'company': company.get('name') or filing.get('company_name'),
        'drhp_listed': _fmt_date(filing.get('report_date')),
        'drhp_filed': _fmt_date(pipe.get('drhp_filing_date')) if pipe.get('drhp_filing_date') else '',
        'industry': pipe.get('industry') or ((state.get('extracts') or {}).get('business') or {}).get('industry') or '',
        'lead_managers': ', '.join(gov.get('lead_managers') or []) or (pipe.get('lead_manager') or ''),
        'segment': (filing.get('segment') or 'mainboard').title(),
        'issue_size': pipe.get('issue_size') or (((state.get('extracts') or {}).get('offer') or {}).get('total_size') or ''),
        'generated': ist.strftime('%d %b %Y %H:%M IST'),
        'prompt_version': prompts.PROMPT_VERSION,
        'version': version,
        'pdf_pages': (state.get('pdf') or {}).get('pages'),
        'sebi_url': filing.get('sebi_page_url'),
        'chittorgarh_url': pipe.get('ipo_url'),
    }


def meta_from_brief(tp) -> dict:
    """Meta for re-rendering a stored two-pager (no graph state available)."""
    bj = tp.brief_json or {}
    comp = bj.get('company') or {}
    pipe = comp.get('pipeline') or {}
    m = tp.methodology_json or {}
    gen = tp.generated_at
    if gen is not None:
        gen = (gen.astimezone(timezone.utc) + timedelta(hours=5, minutes=30)).strftime('%d %b %Y %H:%M IST')
    return {
        'company': tp.company_name, 'drhp_listed': _fmt_date(comp.get('report_date')),
        'drhp_filed': _fmt_date(pipe.get('drhp_filing_date')) if pipe.get('drhp_filing_date') else '',
        'industry': m.get('industry') or pipe.get('industry') or '',
        'lead_managers': pipe.get('lead_manager') or '', 'segment': (comp.get('segment') or 'mainboard').title(),
        'issue_size': pipe.get('issue_size') or '', 'generated': gen or '', 'prompt_version': m.get('prompt_version') or prompts.PROMPT_VERSION,
        'version': tp.version, 'pdf_pages': (m.get('pdf') or {}).get('pages'),
    }


# ── Build ───────────────────────────────────────────────────────────────────

def build_pdf(brief: dict, analysis: dict, meta: dict, compact: float = 1.0) -> bytes:
    with _scaled(compact):
        return _build_pdf(brief, analysis, meta)


def _build_pdf(brief: dict, analysis: dict, meta: dict) -> bytes:
    p1, p2 = brief.get('page1', {}) or {}, brief.get('page2', {}) or {}
    sc = (analysis or {}).get('screen', {}) or {}
    findings = (analysis or {}).get('findings') or []
    derived = set(brief.get('derived_fields') or [])
    buf = io.BytesIO()
    W, H = A4
    lm = rm = 10 * mm
    tm, bm = 8 * mm, 10 * mm
    width = W - lm - rm
    doc = BaseDocTemplate(buf, pagesize=A4, leftMargin=lm, rightMargin=rm, topMargin=tm, bottomMargin=bm,
                          title=f"{meta.get('company')} - Company brief", author='Niveshaay IPO agent')
    footer = (f"Niveshaay Investment Management  ·  IPO agent brief {meta.get('prompt_version')}  ·  generated {meta.get('generated')}"
              f"  ·  v{meta.get('version')}  ·  page refs are DRHP PDF page index  ·  † derived from the DRHP, not stated by the company")

    def on_page(canvas, d):
        canvas.saveState()
        canvas.setFont('Helvetica', 5.8)
        canvas.setFillColor(GREY)
        txt = _clean(footer)
        max_w = width - 16 * mm
        while txt and canvas.stringWidth(txt, 'Helvetica', 5.8) > max_w:
            txt = txt[:-4].rstrip() + '...'
        canvas.drawString(lm, 5.5 * mm, txt)
        canvas.drawRightString(W - rm, 5.5 * mm, f'Page {d.page}')
        canvas.restoreState()

    doc.addPageTemplates([PageTemplate(id='p', frames=[Frame(lm, bm, width, H - tm - bm, leftPadding=0, rightPadding=0,
                                                              topPadding=0, bottomPadding=0)], onPage=on_page)])
    story = []

    # ── Header: identity left, scorecard right ──
    def pill(label, value, hexc):
        t = Table([[_p(f'{label}: {value}', _PILL)]], colWidths=[None], hAlign='RIGHT')
        t.setStyle(TableStyle([('BACKGROUND', (0, 0), (-1, -1), colors.HexColor(hexc)),
                               ('TOPPADDING', (0, 0), (-1, -1), 1.4), ('BOTTOMPADDING', (0, 0), (-1, -1), 1.8),
                               ('LEFTPADDING', (0, 0), (-1, -1), 5), ('RIGHTPADDING', (0, 0), (-1, -1), 5)]))
        return t
    reds = [f"{f.get('test_id')} {TEST_NAMES.get(int(f.get('test_id', 0)), '')}" for f in findings if f.get('flag') == 'red']
    right = Table([[pill('MOAT', sc.get('moat_verdict', '?'), MOAT_COLORS.get(sc.get('moat_verdict'), '#64748b'))],
                   [pill('ACTION', sc.get('action_verdict', '?'), VERDICT_COLORS.get(sc.get('action_verdict'), '#64748b'))],
                   [pill('CONFIDENCE', sc.get('confidence', '?'), '#475569')],
                   [chart_tests(findings, 58 * mm)],
                   [_p('13 tests · green ok · amber note · red flag' + ((' · red: ' + ', '.join(reds)) if reds else ''), ParagraphStyle('tl', parent=_NOTE, fontSize=5.2, leading=6.2, alignment=TA_RIGHT))]],
                  colWidths=[58 * mm], hAlign='RIGHT')
    right.setStyle(TableStyle([('TOPPADDING', (0, 0), (-1, -1), 0.7), ('BOTTOMPADDING', (0, 0), (-1, -1), 0.7),
                               ('LEFTPADDING', (0, 0), (-1, -1), 0), ('RIGHTPADDING', (0, 0), (-1, -1), 0),
                               ('ALIGN', (0, 3), (0, 3), 'RIGHT')]))
    meta_line = ' · '.join(x for x in [f"DRHP listed {meta.get('drhp_listed')}" if meta.get('drhp_listed') else '',
                                       f"filed {meta.get('drhp_filed')}" if meta.get('drhp_filed') else '',
                                       meta.get('segment'), meta.get('industry'), meta.get('issue_size'),
                                       f"LMs: {meta.get('lead_managers')}" if meta.get('lead_managers') else ''] if x)
    left = [Paragraph('NIVESHAAY INVESTMENT MANAGEMENT  ·  COMPANY BRIEF  ·  DRHP SCREEN', _KICKER),
            _p(meta.get('company'), _TITLE), _p(p1.get('s01_one_line'), _SUB), _p(meta_line, _NOTE)]
    head = Table([[left, right]], colWidths=[width - 60 * mm, 60 * mm], hAlign='LEFT')
    head.setStyle(TableStyle([('VALIGN', (0, 0), (-1, -1), 'TOP'), ('LEFTPADDING', (0, 0), (-1, -1), 0),
                              ('RIGHTPADDING', (0, 0), (-1, -1), 0), ('BOTTOMPADDING', (0, 0), (-1, -1), 2)]))
    story += [head, Spacer(1, 1.2 * mm), _band('PAGE 1  ·  THE BUSINESS', 'What it does and who buys it', width), Spacer(1, 1.4 * mm)]
    # ── Screen box ──
    lines = [[_p('MOAT', _CELL_B), _rich(f"<b>{escape(_clean(sc.get('moat_verdict', '')))}</b>. {escape(_clean(sc.get('moat_reason', '')))}", _CELL)],
             [_p('ACTION', _CELL_B), _rich(f"<b>{escape(_clean(sc.get('action_verdict', '')))}</b>. {escape(_clean(sc.get('action_reason', '')))}", _CELL)]]
    if sc.get('deciding_fact'):
        lines.append([_p('DECIDING FACT', _CELL_B), _p(sc['deciding_fact'], _CELL)])
    if sc.get('traps_flagged'):
        lines.append([_p('TRAPS', _CELL_B), _chips(sc['traps_flagged'][:5], RED_L, RED)])
    if sc.get('open_questions'):
        lines.append([_p('OPEN QUESTIONS', _CELL_B), _p('; '.join(sc['open_questions'][:3]) + (f"  (who can answer: {sc['who_can_answer']})" if sc.get('who_can_answer') else ''), _CELL)])
    box = Table(lines, colWidths=[width * .15, width * .85], hAlign='LEFT')
    box.setStyle(TableStyle([('BACKGROUND', (0, 0), (-1, -1), LIGHT), ('BOX', (0, 0), (-1, -1), 0.7, NAVY),
                             ('VALIGN', (0, 0), (-1, -1), 'TOP'), ('TOPPADDING', (0, 0), (-1, -1), 1.8), ('BOTTOMPADDING', (0, 0), (-1, -1), 2.2)]))
    story += [KeepTogether([Paragraph('AT A GLANCE  ·  two verdicts, kept separate', _H), box]), Spacer(1, 1.2 * mm)]

    # ── 02 / 03 side by side ──
    story += [_two_col(_section('02', SECTION_LABELS['s02'], [_p(p1.get('s02_what_it_does'))]),
                       _section('03', SECTION_LABELS['s03'], [_p(p1.get('s03_how_it_makes_money'))]), width, 0.5)]

    # ── 04 revenue split as bars ──
    yrs = p1.get('s04_years') or []
    rows04 = []
    for r in (p1.get('s04_revenue_split') or [])[:7]:
        rows04.append((f"{r.get('segment', '')}{' (trading)' if r.get('is_trading') else ''}", _num(r.get('prev_year_pct')),
                       _num(r.get('latest_year_pct')), _fmt_num(_num(r.get('latest_year_rs_cr'))) if _num(r.get('latest_year_rs_cr')) is not None else ''))
    ch04 = chart_hbars(rows04, yrs, width)
    flow04 = [ch04] if ch04 else ([_table(['Product / segment', f'{yrs[0] if yrs else "Prev"} Rs cr', '%', f'{yrs[1] if len(yrs) > 1 else "Latest"} Rs cr', '%'],
                                           [[f"{r.get('segment', '')}{' (trading)' if r.get('is_trading') else ''}", r.get('prev_year_rs_cr', ''), r.get('prev_year_pct', ''), r.get('latest_year_rs_cr', ''), r.get('latest_year_pct', '')] for r in (p1.get('s04_revenue_split') or [])[:6]],
                                           [width * .4, width * .15, width * .15, width * .15, width * .15])] if p1.get('s04_revenue_split') else [_p('not disclosed in DRHP', _NOTE)])
    flow04 += _sources(p1.get('s04_revenue_split') or [])
    if p1.get('s04_note'):
        flow04.append(_p(p1['s04_note'], _NOTE))
    story += _section('04', SECTION_LABELS['s04'] + (f"  ·  share of revenue, {_short_year(yrs[0])} vs {_short_year(yrs[1])}" if len(yrs) > 1 else ''), flow04)

    # ── 05 plants (with utilisation bars) | 06 customers (grouped bars) ──
    lw = (width - 4 * mm) * 0.56
    rows05 = [[r.get('location', ''), r.get('what_it_makes', ''), r.get('installed_capacity', ''), util_bar(r.get('utilisation'), 24 * mm)]
              for r in (p1.get('s05_plants') or [])[:5]]
    flow05 = [_table(['Location', 'What it makes', 'Installed capacity', 'Utilisation'], rows05,
                     [lw * .27, lw * .28, lw * .25, lw * .2])] if rows05 else [_p('not disclosed in DRHP', _NOTE)]
    flow05 += _sources(p1.get('s05_plants') or [])
    if p1.get('s05_note'):
        flow05.append(_p(p1['s05_note'], _NOTE))
    cy = p1.get('s06_years') or []
    rw = width - 4 * mm - lw
    ch06 = chart_grouped_vbars(cy, [('Largest', [_num(v) for v in (p1.get('s06_largest') or [])], NAVY),
                                    ('Top 5', [_num(v) for v in (p1.get('s06_top5') or [])], GREEN),
                                    ('Top 10', [_num(v) for v in (p1.get('s06_top10') or [])], NAVY_L)], rw, 27 * mm) if cy else None
    flow06 = [ch06] if ch06 else ([_table([''] + cy, [['Largest %'] + list(p1.get('s06_largest') or []), ['Top 5 %'] + list(p1.get('s06_top5') or []), ['Top 10 %'] + list(p1.get('s06_top10') or [])],
                                           [rw * .34] + [rw * .66 / max(1, len(cy))] * len(cy))] if cy else [_p('not disclosed in DRHP', _NOTE)])
    active = [a for a in (p1.get('s06_active') or []) if a and 'not disclosed' not in a.lower()]
    extras = ' '.join(x for x in [f"Active customers: {' / '.join(active)}." if active else '', p1.get('s06_note') or '',
                                  f"Source: {p1['s06_source']}" if p1.get('s06_source') else ''] if x)
    if extras:
        flow06.append(_p(extras, _NOTE))
    story += [_two_col(_section('05', SECTION_LABELS['s05'], flow05), _section('06', SECTION_LABELS['s06'] + '  ·  % of revenue', flow06), width, 0.56)]

    # ── 07 market position ──
    def comm_tag(v):
        v = (v or 'unknown').lower()
        col = {'yes': ('#fef3c7', '#b45309', 'issuer-commissioned'), 'no': ('#dcfce7', '#0d3d21', 'independent')}.get(v, ('#f1f5f9', '#475569', 'unknown'))
        return _rich(f"<font backColor='{col[0]}' color='{col[1]}'>&nbsp;{col[2]}&nbsp;</font>", _CELL)
    rows07 = [[c.get('claim', ''), c.get('exact_scope', ''), c.get('source', ''), comm_tag(c.get('commissioned_by_issuer'))] for c in (p1.get('s07_claims') or [])[:5]]
    if rows07:
        flow07 = [_table(['The claim', 'Exact scope', 'Source', 'Commissioned?'], rows07, [width * .36, width * .28, width * .22, width * .14])]
        if p1.get('s07_note'):
            flow07.append(_p(p1['s07_note'], _NOTE))
    else:
        flow07 = [_callout('No share data in the DRHP', p1.get('s07_note') or 'No scoped, attributed market-share claim was found.', width, bg=AMBER_L, border=colors.HexColor('#fcd34d'), title_color=AMBER)]
    story += _section('07', SECTION_LABELS['s07'] + '  ·  read first', flow07)

    # ── 08 competitors as chips ──
    comps = [f"{c.get('name')}{' (listed)' if c.get('listed') == 'yes' else ''}" for c in (p1.get('s08_competitors') or [])[:4]]
    flow08 = []
    ch = _chips(comps, LIGHT, INK)
    if ch:
        flow08.append(ch)
    notes = '; '.join(f"{c.get('name')}: {c['note']}" for c in (p1.get('s08_competitors') or [])[:3] if c.get('note'))
    if notes:
        flow08.append(_p(notes, _NOTE))
    if p1.get('s08_differentiation'):
        flow08.append(_rich(f"<b>What a customer gets here:</b> {escape(_clean(p1['s08_differentiation']))}", _BODY))
    story += _section('08', SECTION_LABELS['s08'], flow08 or [_p('not disclosed in DRHP', _NOTE)])

    # ══ Page 2 ══
    story += [PageBreak(), _band('PAGE 2  ·  THE NUMBERS AND THE OFFER', 'What it earns and what it is raising', width), Spacer(1, 1.6 * mm)]
    cols = p2.get('s09_columns') or []
    rowmap = {}
    for r in (p2.get('s09_rows') or []):
        rowmap[(r.get('metric') or '').lower()] = r.get('values') or []

    def series(*keys):
        for k, vals in rowmap.items():
            if any(kk in k for kk in keys):
                return [_num(v) for v in vals] + [None] * (len(cols) - len(vals))
        return [None] * len(cols)
    rev = series('revenue from operations', 'revenue')
    ebm = series('ebitda margin')
    pam = series('pat margin')
    roce = series('capital employed', 'roce')
    ronw = series('net worth %', 'ronw', 'return on net worth', 'roe')
    de = series('debt/equity', 'debt to equity', 'debt-equity')
    ccc = series('cash conversion')
    if cols:
        tile_w = (width - 5 * 2 * mm) / 6
        tiles = [kpi_tile('REVENUE, Rs cr', cols, rev, 'cr', tile_w), kpi_tile('EBITDA MARGIN', cols, ebm, 'pct', tile_w),
                 kpi_tile('PAT MARGIN', cols, pam, 'pct', tile_w), kpi_tile('RoCE', cols, roce, 'pct', tile_w),
                 kpi_tile('RoNW', cols, ronw, 'pct', tile_w), kpi_tile('DEBT / EQUITY', cols, de, 'ratio', tile_w, higher_better=False)]
        tt = Table([tiles], colWidths=[tile_w + 2 * mm] * 6, hAlign='LEFT')
        tt.setStyle(TableStyle([('LEFTPADDING', (0, 0), (-1, -1), 0), ('RIGHTPADDING', (0, 0), (-1, -1), 2 * mm),
                                ('TOPPADDING', (0, 0), (-1, -1), 0), ('BOTTOMPADDING', (0, 0), (-1, -1), 0)]))
        story.append(tt)
        story.append(Spacer(1, 1.6 * mm))
        # revenue chart | secondary table
        lw2 = (width - 4 * mm) * 0.5
        ch09 = chart_revenue(cols, rev, ebm, pam, lw2, 30 * mm)
        sec_rows = []
        for label, keys in (('EBITDA, Rs cr', ('ebitda',)), ('PAT, Rs cr', ('pat', 'profit after tax')), ('Net worth', ('net worth',)),
                            ('Total borrowings', ('borrowing', 'debt')), ('Cash conversion cycle, days', ('cash conversion',)),
                            ('Cash from operations', ('cash from operations', 'operating cash', 'cfo'))):
            for k, vals in rowmap.items():
                if any(kk in k for kk in keys) and 'margin' not in k and 'equity' not in k:
                    sec_rows.append([label] + [v if v else '—' for v in vals][:len(cols)])
                    break
        rw2 = width - 4 * mm - lw2
        sec_tbl = _table(['Rs crore, restated consolidated'] + [_short_year(c) for c in cols], sec_rows,
                         [rw2 * .42] + [rw2 * .58 / max(1, len(cols))] * len(cols)) if sec_rows else _p('', _NOTE)
        stub = next((c for c in cols if not re.match(r'^\s*(FY|Fiscal)\s*\d', str(c), re.I)), None)
        right09 = [sec_tbl] + _sources(p2.get('s09_rows') or []) + ([_p(f"Stub column '{stub}' is the exact period; not annualised.", _NOTE)] if stub else []) + ([_p(p2['s09_note'], _NOTE)] if p2.get('s09_note') else [])
        story += _section('09', SECTION_LABELS['s09'], [_two_col([ch09] if ch09 else [_p('revenue series not numeric', _NOTE)], right09, width, 0.5)])
    else:
        story += _section('09', SECTION_LABELS['s09'], [_p('not disclosed in DRHP', _NOTE)])

    # ── 10 margin moves with arrows | 11 forward visibility ──
    mm_rows = []
    for m in (p2.get('s10_margin_moves') or [])[:4]:
        b = _num(m.get('move_bps'))
        arrow = ('^' if b >= 0 else 'v') if b is not None else ''
        col = '#22913f' if (b or 0) >= 0 else '#be123c'
        q = (m.get('quantified') or '').strip()
        mm_rows.append([m.get('period', ''), m.get('metric', ''), _rich(f"<font color='{col}'><b>{arrow} {escape(_clean(m.get('move_bps', '')))}</b></font>", _CELL),
                        m.get('mechanism', '') or 'unexplained in DRHP', (q[:110] + '...') if len(q) > 110 else q])
    lw3 = (width - 4 * mm) * 0.62
    flow10 = [_table(['Period', 'Metric', 'Move', 'Mechanism', 'Quantified'], mm_rows, [lw3 * .17, lw3 * .14, lw3 * .11, lw3 * .36, lw3 * .22])] if mm_rows else \
        [_callout('No margin move over 300 bps', p2.get('s10_note') or 'No EBITDA or PAT margin move exceeded 300 basis points in the disclosed years.', lw3, bg=GREEN_L, border=colors.HexColor('#86efac'), title_color=GREEN_DK)]
    if mm_rows and p2.get('s10_note'):
        flow10.append(_p(p2['s10_note'], _NOTE))
    story += [_two_col(_section('10', SECTION_LABELS['s10'], flow10),
                       _section('11', SECTION_LABELS['s11'], [_p(p2.get('s11_forward_visibility') or 'not disclosed in DRHP')]), width, 0.62)]

    # ── 12 ownership | 13 offer ──
    cap = p2.get('s12_cap_table') or []
    buckets = {}
    for c in cap:
        v = _num(c.get('pct_pre_issue'))
        if v is None:
            continue
        ht = (c.get('holder_type') or 'other').lower()
        key = next((k for k, _ in HOLDER_COLORS if k in ht), 'other')
        buckets[key] = buckets.get(key, 0) + v
    listed_total = sum(buckets.values())
    if 0 < listed_total < 99.5:
        buckets['other'] = buckets.get('other', 0) + (100 - listed_total)
    parts12 = [(k.replace('pe/vc', 'PE/VC').title() if k != 'pe/vc' else 'PE/VC', buckets.get(k, 0), col) for k, col in HOLDER_COLORS if buckets.get(k)]
    lw4 = (width - 4 * mm) * 0.5
    ch12 = chart_stacked(parts12, lw4, 7 * mm, 'Pre-issue holding by type')
    rows12 = [[c.get('shareholder', ''), c.get('pct_pre_issue', ''), c.get('holder_type', ''), c.get('year_in', ''), c.get('avg_cost_per_share', '')] for c in cap[:6]]
    flow12 = ([ch12] if ch12 else []) + ([_table(['Shareholder', '% pre', 'Type', 'Year in', 'Avg cost'], rows12, [lw4 * .33, lw4 * .11, lw4 * .2, lw4 * .17, lw4 * .19])] if rows12 else [_p('not disclosed in DRHP', _NOTE)])
    flow12 += _sources(cap)
    if p2.get('s12_last_valuation') and 'not disclosed' not in p2['s12_last_valuation'].lower():
        flow12.append(_p(p2['s12_last_valuation'], _NOTE))
    # offer: fresh vs OFS from the objects/OFS or summary text
    rw4 = width - 4 * mm - lw4
    objs = p2.get('s13_objects') or []
    obj_rows = [(o.get('object', ''), _num(o.get('rs_cr'))) for o in objs]
    obj_total = sum(v for _, v in obj_rows if v)
    ofs = p2.get('s13_ofs') or []
    flow13 = [_p(p2.get('s13_offer_summary'))]
    ofs_rs = sum(v for v in (_num(o.get('rs_cr_or_shares')) for o in ofs if 'share' not in str(o.get('rs_cr_or_shares', '')).lower()) if v)
    if obj_total and ofs_rs:
        ch13 = chart_stacked([('Fresh issue', obj_total, GREEN), ('Offer for sale', ofs_rs, AMBER)], rw4, 7 * mm, 'Fresh vs OFS, Rs cr')
        if ch13:
            flow13.append(ch13)
    elif obj_total and not ofs:
        flow13.append(_callout('100% fresh issue', 'Nobody is selling: a real fundraise.', rw4, bg=GREEN_L, border=colors.HexColor('#86efac'), title_color=GREEN_DK))
    if obj_rows:
        maxo = max([v for _, v in obj_rows if v] + [1.0])
        rows13 = []
        for (name, v), o in zip(obj_rows, objs[:6]):
            d = Drawing(26 * mm, 3.4 * mm)
            if v:
                d.add(Rect(0, 0.4 * mm, 26 * mm * v / maxo, 2.6 * mm, fillColor=GREEN if 'general corporate' not in name.lower() else GREY_L, strokeColor=None))
            rows13.append([name, _fmt_num(v) if v is not None else (o.get('rs_cr') or '—'), d, o.get('starts_paying_off', '')])
        flow13.append(_table(['Object of the fresh issue', 'Rs cr', '', 'Starts paying off'], rows13, [rw4 * .42, rw4 * .12, rw4 * .3, rw4 * .16]))
    if ofs:
        flow13.append(_table(['Selling shareholder', 'Amount', '% of holding', 'Type'],
                             [[o.get('seller', ''), o.get('rs_cr_or_shares', ''), o.get('pct_of_holding', ''), o.get('holder_type', '')] for o in ofs[:4]],
                             [rw4 * .4, rw4 * .26, rw4 * .18, rw4 * .16]))
    flow13 += _sources(objs + ofs)
    if p2.get('s13_note'):
        flow13.append(_p(p2['s13_note'], _NOTE))
    story += [_two_col(_section('12', SECTION_LABELS['s12'], flow12), _section('13', SECTION_LABELS['s13'], flow13), width, 0.5)]

    # ── 14 ratings timeline ──
    ratings = p2.get('s14_ratings') or []
    evs = []
    for r in ratings:
        dt = _parse_date(r.get('date'))
        act = (r.get('action') or '').lower()
        bad = any(k in act for k in ('downgrad', 'not co', 'withdraw', 'suspend')) or bool((r.get('red_flag') or '').strip())
        col = RED if bad else (AMBER if 'upgrad' in act else GREEN)
        evs.append((dt, f"{r.get('agency', '')} {r.get('rating', '')} · {r.get('action', '')}".strip(), col))
    ch14 = chart_timeline(evs, width, 21 * mm) if sum(1 for e in evs if e[0]) >= 2 else None
    flow14 = [ch14] if ch14 else ([_table(['Agency', 'Date', 'Rating', 'Outlook', 'Action', 'Remark'], [[r.get('agency', ''), r.get('date', ''), r.get('rating', ''), r.get('outlook', ''), r.get('action', ''), r.get('red_flag') or r.get('note', '')] for r in ratings[:5]],
                                            [width * .14, width * .13, width * .17, width * .1, width * .13, width * .33])] if ratings else [])
    flags = [r.get('red_flag') for r in ratings if (r.get('red_flag') or '').strip() and r.get('red_flag', '').strip().lower() not in ('no', 'none')]
    if flags:
        flow14.append(_rich("<font color='#be123c'><b>Red flags:</b></font> " + escape(_clean('; '.join(flags[:3]))), _SMALL))
    if p2.get('s14_note'):
        flow14.append(_p(p2['s14_note'], _NOTE))
    if not flow14:
        flow14 = [_callout('Unrated', 'No rating rationale found in the last 24 months.', width)]
    story += _section('14', SECTION_LABELS['s14'], flow14)

    # ── 15 risks as three callouts ──
    risks = (p2.get('s15_risks') or [])[:3]
    if risks:
        cw = (width - 2 * 3 * mm) / 3
        cells = [_callout(f'Risk {i + 1}', r, cw, bg=RED_L if i == 0 else LIGHT, border=colors.HexColor('#fecdd3') if i == 0 else RULE, title_color=RED if i == 0 else NAVY) for i, r in enumerate(risks)]
        rt = Table([cells], colWidths=[cw + 3 * mm] * 3, hAlign='LEFT')
        rt.setStyle(TableStyle([('LEFTPADDING', (0, 0), (-1, -1), 0), ('RIGHTPADDING', (0, 0), (-1, -1), 3 * mm), ('TOPPADDING', (0, 0), (-1, -1), 0), ('BOTTOMPADDING', (0, 0), (-1, -1), 0), ('VALIGN', (0, 0), (-1, -1), 'TOP')]))
        flow15 = [rt] + ([_p(p2['s15_note'], _NOTE)] if p2.get('s15_note') else [])
    else:
        flow15 = [_p('not derived', _NOTE)]
    story += _section('15', SECTION_LABELS['s15'], flow15, derived='s15' in derived)

    # ── 16 legal | 17 status ──
    rpt = p2.get('s16_related_party') or []
    flow16 = [_p(p2.get('s16_legal'))]
    if rpt:
        lw5 = (width - 4 * mm) * 0.64
        flow16.append(_table(['Related party', 'Revenue %', 'Purchases %', 'Other'], [[r.get('year', ''), r.get('revenue_pct', ''), r.get('purchases_pct', ''), r.get('other', '')] for r in rpt[:3]],
                             [lw5 * .18, lw5 * .14, lw5 * .16, lw5 * .52]))
        flow16 += _sources(rpt)
    story += [_two_col(_section('16', SECTION_LABELS['s16'], flow16), _section('17', SECTION_LABELS['s17'], [_p(p2.get('s17_status'))], derived='s17' in derived), width, 0.64)]

    doc.build(story)
    return buf.getvalue()


def build_markdown(brief: dict, analysis: dict, meta: dict) -> str:
    p1, p2 = brief.get('page1', {}) or {}, brief.get('page2', {}) or {}
    sc = (analysis or {}).get('screen', {}) or {}
    out = [f"# {meta.get('company')} — Company brief", '',
           f"*DRHP listed {meta.get('drhp_listed')} · {meta.get('segment')} · {meta.get('industry')} · generated {meta.get('generated')} · v{meta.get('version')} · prompt {meta.get('prompt_version')}*", '',
           f"**Moat:** {sc.get('moat_verdict')} — {sc.get('moat_reason')}", '', f"**Action:** {sc.get('action_verdict')} — {sc.get('action_reason')}", '']
    if sc.get('deciding_fact'):
        out += [f"**Deciding fact:** {sc['deciding_fact']}", '']
    out += [f"**Confidence:** {sc.get('confidence')}", '', '## Page 1 · The business', '']

    def tbl(header, rows):
        if not rows:
            return ['_not disclosed in DRHP_', '']
        s = ['| ' + ' | '.join(header) + ' |', '|' + '---|' * len(header)]
        s += ['| ' + ' | '.join(str(c or '').replace('|', '/').replace('\n', ' ') for c in r) + ' |' for r in rows]
        return s + ['']

    out += [f"### 01 {SECTION_LABELS['s01']}", p1.get('s01_one_line', ''), '', f"### 02 {SECTION_LABELS['s02']}", p1.get('s02_what_it_does', ''), '',
            f"### 03 {SECTION_LABELS['s03']}", p1.get('s03_how_it_makes_money', ''), '', f"### 04 {SECTION_LABELS['s04']}"]
    yrs = (p1.get('s04_years') or ['', '']) + ['', '']
    out += tbl(['Segment', f'{yrs[0]} Rs cr', '%', f'{yrs[1]} Rs cr', '%', 'Source'],
               [[r.get('segment') + (' (trading)' if r.get('is_trading') else ''), r.get('prev_year_rs_cr'), r.get('prev_year_pct'), r.get('latest_year_rs_cr'), r.get('latest_year_pct'), r.get('source')] for r in p1.get('s04_revenue_split') or []])
    if p1.get('s04_note'):
        out += [p1['s04_note'], '']
    out += [f"### 05 {SECTION_LABELS['s05']}"] + tbl(['Location', 'Makes', 'Capacity', 'Utilisation', 'Notes', 'Source'],
                                                     [[r.get('location'), r.get('what_it_makes'), r.get('installed_capacity'), r.get('utilisation'), r.get('notes'), r.get('source')] for r in p1.get('s05_plants') or []])
    if p1.get('s05_note'):
        out += [p1['s05_note'], '']
    cy = p1.get('s06_years') or []
    out += [f"### 06 {SECTION_LABELS['s06']}"] + tbl([''] + cy, [['Largest customer %'] + list(p1.get('s06_largest') or []), ['Top 5 %'] + list(p1.get('s06_top5') or []),
                                                                  ['Top 10 %'] + list(p1.get('s06_top10') or []), ['Active customers'] + list(p1.get('s06_active') or [])])
    if p1.get('s06_note') or p1.get('s06_source'):
        out += [' '.join(x for x in [p1.get('s06_note', ''), f"Source: {p1['s06_source']}" if p1.get('s06_source') else ''] if x), '']
    out += [f"### 07 {SECTION_LABELS['s07']}"] + tbl(['Claim', 'Exact scope', 'Source', 'Commissioned?'],
                                                     [[c.get('claim'), c.get('exact_scope'), c.get('source'), c.get('commissioned_by_issuer')] for c in p1.get('s07_claims') or []])
    if p1.get('s07_note'):
        out += [p1['s07_note'], '']
    out += [f"### 08 {SECTION_LABELS['s08']}"] + [f"- {c.get('name')} ({c.get('listed')}) {c.get('note', '')}" for c in p1.get('s08_competitors') or []] + ['', p1.get('s08_differentiation', ''), '']

    out += ['## Page 2 · The numbers and the offer', '', f"### 09 {SECTION_LABELS['s09']}"]
    cols = p2.get('s09_columns') or []
    out += tbl(['Rs crore'] + cols, [[r.get('metric')] + list(r.get('values') or []) for r in p2.get('s09_rows') or []])
    if p2.get('s09_note'):
        out += [p2['s09_note'], '']
    out += [f"### 10 {SECTION_LABELS['s10']}"] + tbl(['Period', 'Metric', 'Move', 'Mechanism', 'Quantified'],
                                                     [[m.get('period'), m.get('metric'), m.get('move_bps'), m.get('mechanism'), m.get('quantified')] for m in p2.get('s10_margin_moves') or []])
    if p2.get('s10_note'):
        out += [p2['s10_note'], '']
    out += [f"### 11 {SECTION_LABELS['s11']}", p2.get('s11_forward_visibility') or 'not disclosed in DRHP', '']
    out += [f"### 12 {SECTION_LABELS['s12']}"] + tbl(['Shareholder', '% pre-issue', 'Type', 'Year in', 'Avg cost', 'Source'],
                                                     [[c.get('shareholder'), c.get('pct_pre_issue'), c.get('holder_type'), c.get('year_in'), c.get('avg_cost_per_share'), c.get('source')] for c in p2.get('s12_cap_table') or []])
    if p2.get('s12_last_valuation'):
        out += [p2['s12_last_valuation'], '']
    out += [f"### 13 {SECTION_LABELS['s13']}", p2.get('s13_offer_summary', ''), '']
    out += tbl(['Object', 'Rs cr', 'What it buys', 'Starts paying off', 'Source'], [[o.get('object'), o.get('rs_cr'), o.get('what_it_buys'), o.get('starts_paying_off'), o.get('source')] for o in p2.get('s13_objects') or []])
    if p2.get('s13_ofs'):
        out += tbl(['Seller', 'Amount', '% of holding', 'Type', 'Source'], [[o.get('seller'), o.get('rs_cr_or_shares'), o.get('pct_of_holding'), o.get('holder_type'), o.get('source')] for o in p2.get('s13_ofs')])
    if p2.get('s13_note'):
        out += [p2['s13_note'], '']
    out += [f"### 14 {SECTION_LABELS['s14']}"] + tbl(['Agency', 'Date', 'Rating', 'Outlook', 'Action', 'Remark'],
                                                     [[r.get('agency'), r.get('date'), r.get('rating'), r.get('outlook'), r.get('action'), r.get('red_flag') or r.get('note')] for r in p2.get('s14_ratings') or []])
    if p2.get('s14_note'):
        out += [p2['s14_note'], '']
    out += [f"### 15 {SECTION_LABELS['s15']} †"] + [f"{i + 1}. {r}" for i, r in enumerate(p2.get('s15_risks') or [])] + ['']
    out += [f"### 16 {SECTION_LABELS['s16']}", p2.get('s16_legal', ''), ''] + tbl(['Year', 'RPT revenue %', 'RPT purchases %', 'Other'], [[r.get('year'), r.get('revenue_pct'), r.get('purchases_pct'), r.get('other')] for r in p2.get('s16_related_party') or []])
    out += [f"### 17 {SECTION_LABELS['s17']} †", p2.get('s17_status', ''), '']

    out += ['## Screen: the 13 tests', '']
    for f in (analysis or {}).get('findings') or []:
        flag = f" **[{f.get('flag')}]**" if f.get('flag') and f.get('flag') != 'none' else ''
        out += [f"**{f.get('test_id')}. {f.get('title')}**{flag}  ", f.get('answer', ''), '']
        for e in f.get('evidence') or []:
            out += [f"> {e.get('quote')} — {e.get('source')}"]
        if f.get('where_looked'):
            out += [f"_Where we looked: {f['where_looked']}_"]
        out += ['']
    if sc.get('traps_flagged'):
        out += ['**Traps flagged:** ' + '; '.join(sc['traps_flagged']), '']
    if sc.get('open_questions'):
        out += ['**Open questions:** ' + '; '.join(sc['open_questions']) + (f" (who can answer: {sc.get('who_can_answer')})" if sc.get('who_can_answer') else ''), '']
    out += ['---', '† derived from the DRHP by the agent, not stated by the company. Page references are the DRHP PDF page index.']
    return '\n'.join(out)
