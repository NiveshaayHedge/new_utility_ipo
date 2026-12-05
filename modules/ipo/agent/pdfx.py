"""Page text and section detection for DRHP PDFs.

DRHPs follow SEBI's ICDR chapter order, so we locate chapters by scanning the
first lines of every page for the standard headings and calibrate against the
table of contents. Text handed to the LLM carries '[p.N]' markers (PDF page
index, 1-based) so every extracted fact can be cited as 'DRHP p.N'."""
from __future__ import annotations

import json
import os
import re
import statistics

import pypdfium2 as pdfium

SECTIONS: list[tuple[str, list[str]]] = [
    ('summary', ['SUMMARY OF THE OFFER DOCUMENT', 'SUMMARY OF OFFER DOCUMENT', 'SUMMARY OF THE ISSUE DOCUMENT',
                 'SUMMARY OF THE DRAFT RED HERRING PROSPECTUS']),
    ('risk_factors', ['RISK FACTORS']),
    ('the_offer', ['THE OFFER', 'THE ISSUE']),
    ('summary_financials', ['SUMMARY OF FINANCIAL INFORMATION', 'SUMMARY FINANCIAL INFORMATION',
                            'SUMMARY OF RESTATED']),
    ('general_information', ['GENERAL INFORMATION']),
    ('capital_structure', ['CAPITAL STRUCTURE']),
    ('objects', ['OBJECTS OF THE OFFER', 'OBJECTS OF THE ISSUE', 'OBJECTS OF THE FRESH ISSUE']),
    ('basis_for_offer_price', ['BASIS FOR OFFER PRICE', 'BASIS FOR ISSUE PRICE', 'BASIS FOR THE OFFER PRICE',
                               'BASIS FOR THE ISSUE PRICE']),
    ('industry', ['INDUSTRY OVERVIEW']),
    ('business', ['OUR BUSINESS']),
    ('regulations', ['KEY INDUSTRY REGULATIONS', 'KEY REGULATIONS AND POLICIES', 'KEY REGULATIONS']),
    ('history', ['HISTORY AND CERTAIN CORPORATE MATTERS', 'HISTORY AND CORPORATE STRUCTURE',
                 'HISTORY AND CERTAIN OTHER CORPORATE MATTERS']),
    ('management', ['OUR MANAGEMENT']),
    ('promoters', ['OUR PROMOTERS AND PROMOTER GROUP', 'OUR PROMOTER AND PROMOTER GROUP', 'OUR PROMOTERS',
                   'OUR PROMOTER']),
    ('dividend', ['DIVIDEND POLICY']),
    ('restated_financials', ['RESTATED CONSOLIDATED FINANCIAL', 'RESTATED FINANCIAL', 'RESTATED IND AS',
                             'FINANCIAL STATEMENTS', 'FINANCIAL INFORMATION']),
    ('other_financial_info', ['OTHER FINANCIAL INFORMATION']),
    ('capitalisation', ['CAPITALISATION STATEMENT', 'CAPITALIZATION STATEMENT']),
    ('indebtedness', ['FINANCIAL INDEBTEDNESS']),
    ('mdna', ["MANAGEMENT'S DISCUSSION AND ANALYSIS", 'MANAGEMENT DISCUSSION AND ANALYSIS',
              "MANAGEMENTS DISCUSSION AND ANALYSIS"]),
    ('litigation', ['OUTSTANDING LITIGATION']),
    ('approvals', ['GOVERNMENT AND OTHER APPROVALS', 'GOVERNMENT AND OTHER STATUTORY APPROVALS',
                   'GOVERNMENT APPROVALS']),
    ('regulatory_disclosures', ['OTHER REGULATORY AND STATUTORY DISCLOSURES']),
    ('offer_structure', ['OFFER STRUCTURE', 'ISSUE STRUCTURE']),
    ('terms', ['TERMS OF THE OFFER', 'TERMS OF THE ISSUE']),
    ('procedure', ['OFFER PROCEDURE', 'ISSUE PROCEDURE']),
    ('foreign_ownership', ['RESTRICTIONS ON FOREIGN OWNERSHIP']),
    ('articles', ['MAIN PROVISIONS OF THE ARTICLES', 'MAIN PROVISIONS OF ARTICLES', 'DESCRIPTION OF EQUITY SHARES']),
    ('material_contracts', ['MATERIAL CONTRACTS AND DOCUMENTS']),
    ('declaration', ['DECLARATION']),
]
_ALL_VARIANTS = [v for _, vs in SECTIONS for v in vs]

_TOC_MIN_HITS = 6
_PREFIX_RE = re.compile(r"^(?:SECTION\s*[-–—:]?\s*[IVXLC\d]+\s*[-–—:.]?\s*)+")
_BARE_NUM_RE = re.compile(r'^\d{1,4}$')
_TOC_LINE_RE = re.compile(r'^(.*?)\s*[.·…]{2,}\s*(\d{1,3})\s*$')


# ── Pages ───────────────────────────────────────────────────────────────────

def extract_pages(path: str) -> list[str]:
    pdf = pdfium.PdfDocument(path)
    out = []
    for i in range(len(pdf)):
        try:
            out.append(pdf[i].get_textpage().get_text_range())
        except Exception:  # noqa: BLE001
            out.append('')
    return out


def save_pages(pages: list[str], path: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(pages, f, ensure_ascii=False)


def load_pages(path: str) -> list[str]:
    with open(path, encoding='utf-8') as f:
        return json.load(f)


# ── Section detection ───────────────────────────────────────────────────────

def _norm(s: str) -> str:
    s = (s.upper().replace('’', "'").replace('‘', "'")
         .replace('“', '"').replace('”', '"').replace('–', '-').replace('—', '-'))
    return re.sub(r'\s+', ' ', s).strip()


def _match_heading(line: str, variants: list[str]) -> bool:
    line = _PREFIX_RE.sub('', line).strip(' -:.')
    for v in variants:
        if line == v or (line.startswith(v) and len(line) <= len(v) + 70):
            return True
    return False


def _toc_pages(pages: list[str]) -> list[int]:
    out = []
    for i, p in enumerate(pages[:25]):
        t = _norm(p)
        hits = sum(1 for v in _ALL_VARIANTS if v in t)
        if hits >= _TOC_MIN_HITS and ('CONTENTS' in t or hits >= 10):
            out.append(i)
    return out


def _parse_toc(pages: list[str], toc_idx: list[int]) -> dict[str, int]:
    """canonical key -> printed page number, from dotted-leader TOC lines."""
    out: dict[str, int] = {}
    if not toc_idx:
        return out
    lines = []
    for i in toc_idx:
        lines.extend(l for l in pages[i].splitlines() if l.strip())
    carry = ''
    for raw in lines:
        line = _norm(raw)
        m = _TOC_LINE_RE.match(line)
        if not m:
            carry = (carry + ' ' + line).strip() if len(carry) < 160 else line
            continue
        head, page = (carry + ' ' + m.group(1)).strip(), int(m.group(2))
        carry = ''
        for key, variants in SECTIONS:
            if key in out:
                continue
            if _match_heading(head, variants) or any(head.endswith(v) for v in variants):
                out[key] = page
                break
    return out


def find_sections(pages: list[str]) -> dict[str, dict]:
    """Return {key: {'start': i, 'end': j, 'source': 'scan'|'toc'}} (0-based, end exclusive)."""
    toc_idx = _toc_pages(pages)
    last_toc = max(toc_idx) if toc_idx else min(6, len(pages) - 1)
    cands: dict[str, list[int]] = {k: [] for k, _ in SECTIONS}
    for i in range(last_toc + 1, len(pages)):
        head = pages[i][:900]
        lines = [_norm(l) for l in head.splitlines() if l.strip()][:10]
        if lines and _BARE_NUM_RE.match(lines[0]):
            lines = lines[1:]
        for key, variants in SECTIONS:
            if any(_match_heading(l, variants) for l in lines[:6]):
                cands[key].append(i)

    toc = _parse_toc(pages, toc_idx)
    offsets = []
    for key, printed in toc.items():
        for c in cands.get(key, []):
            d = (c + 1) - printed
            if 0 <= d <= 60:
                offsets.append(d)
                break
    offset = int(statistics.median(offsets)) if offsets else None

    found: dict[str, dict] = {}
    for key, _ in SECTIONS:
        cs = cands.get(key, [])
        chosen, src = None, 'scan'
        if key in toc and offset is not None:
            expected = toc[key] + offset - 1
            near = [c for c in cs if abs(c - expected) <= 8]
            if near:
                chosen = min(near, key=lambda c: abs(c - expected))
            elif 0 <= expected < len(pages):
                chosen, src = expected, 'toc'
        elif cs:
            chosen = cs[0]
        if chosen is not None:
            found[key] = {'start': int(chosen), 'source': src}

    order = sorted(found.items(), key=lambda kv: kv[1]['start'])
    for n, (key, info) in enumerate(order):
        nxt = order[n + 1][1]['start'] if n + 1 < len(order) else len(pages)
        info['end'] = max(int(nxt), info['start'] + 1)
    return found


# ── Text selection helpers ──────────────────────────────────────────────────

def block(pages: list[str], i: int) -> str:
    return f"[p.{i + 1}]\n{pages[i].strip()}\n\n"


def section_range(sections: dict, key: str) -> list[int]:
    s = sections.get(key)
    return list(range(s['start'], s['end'])) if s else []


def find_pages(pages: list[str], pattern: str, idxs: list[int]) -> list[int]:
    rx = re.compile(pattern, re.I)
    return [i for i in idxs if rx.search(pages[i])]


def take(pages: list[str], idxs: list[int], max_chars: int) -> str:
    """Concatenate page blocks in order until the budget is spent."""
    out, used = [], 0
    for i in idxs:
        b = block(pages, i)
        if used + len(b) > max_chars:
            room = max_chars - used
            if room > 600:
                out.append(b[:room] + '\n[...truncated]\n')
            break
        out.append(b)
        used += len(b)
    return ''.join(out)


def take_head_tail(pages: list[str], idxs: list[int], max_chars: int, head_ratio: float = 0.7) -> str:
    total = sum(len(pages[i]) + 12 for i in idxs)
    if total <= max_chars:
        return take(pages, idxs, max_chars)
    head = take(pages, idxs, int(max_chars * head_ratio))
    tail_budget = max_chars - len(head)
    tail_idxs = []
    acc = 0
    for i in reversed(idxs):
        acc += len(pages[i]) + 12
        tail_idxs.insert(0, i)
        if acc >= tail_budget:
            break
    return head + '\n[...middle omitted...]\n\n' + take(pages, tail_idxs, tail_budget)


def dedupe(idxs: list[int]) -> list[int]:
    seen, out = set(), []
    for i in idxs:
        if i not in seen:
            seen.add(i)
            out.append(i)
    return sorted(out)
