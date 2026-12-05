"""extract: locate the DRHP chapters, assemble six targeted text packs and
run the fast model over each with a strict schema."""
from __future__ import annotations

import logging
import time

from modules.ipo.agent import config as cfg, llm, pdfx, prompts
from modules.ipo.agent.schemas import (BusinessExtract, CustomerExtract, FinancialExtract,
                                       GovernanceExtract, MarketExtract, OfferExtract)

logger = logging.getLogger(__name__)

PACK_SCHEMAS = {
    'business': BusinessExtract, 'customers': CustomerExtract, 'market': MarketExtract,
    'financials': FinancialExtract, 'offer': OfferExtract, 'governance': GovernanceExtract,
}

_RATING_RX = r'CRISIL|CARE Ratings|ICRA|Acuit|India Ratings|Infomerics|Brickwork'
_REPORT_RX = r'market share|share of|%\s*(of the|share)|1Lattice|CRISIL MI&A|Redseer|Ken Research|CARE Advisory|Horwath|D&B|Dun & Bradstreet|Frost & Sullivan|commissioned|Technopak|Wazir|Praxis|IMARC|Mordor'


def build_packs(pages: list[str], sections: dict, dap_pages: list[str] | None) -> dict[str, str]:
    S = lambda k: pdfx.section_range(sections, k)  # noqa: E731
    F = lambda pat, idxs: pdfx.find_pages(pages, pat, idxs)  # noqa: E731
    B = cfg.PACK_CHARS
    packs: dict[str, str] = {}

    dap = ''
    if dap_pages:
        dap = 'DRAFT ABRIDGED PROSPECTUS (short companion document; page markers are DAP pages)\n' + \
              pdfx.take(dap_pages, list(range(len(dap_pages))), 60_000).replace('[p.', '[dap p.')

    summary = pdfx.take(pages, S('summary'), 70_000)
    packs['business'] = (dap + '\n' + summary + '\n' +
                         pdfx.take_head_tail(pages, S('business'), B['business'] - len(dap) - len(summary) - 200))

    cust_idx = pdfx.dedupe(F(r'top\s*(five|5|ten|10)|largest customer|customer concentration|our (top|key) customers',
                             S('risk_factors') + S('business') + S('summary') + S('mdna')))
    packs['customers'] = summary[:30_000] + '\n' + pdfx.take(pages, cust_idx, B['customers'] - 30_000)

    mkt_idx = pdfx.dedupe(F(_REPORT_RX, S('industry'))[:60] +
                          F(r'competitive strength|market share|competition|competitor|market position|leading|largest',
                            S('business'))[:40] + F(_REPORT_RX, S('summary')))
    packs['market'] = pdfx.take(pages, mkt_idx, B['market'])

    fin_idx = pdfx.dedupe(S('summary_financials') + F(r'financial information|EBITDA|Return on|Net worth', S('summary')) +
                          S('basis_for_offer_price') + S('other_financial_info') + S('capitalisation') + S('indebtedness')[:6] +
                          F(r'results of operations|significant factors|seasonal|EBITDA|margin|Fiscal 20\d\d compared|increase in revenue',
                            S('mdna'))[:45] +
                          F(r'Restated Consolidated Statement of Profit|Statement of Cash Flow|Key Audit Matter|government grant|subsidy|deferred tax|exceptional item|other income',
                            S('restated_financials'))[:18])
    packs['financials'] = pdfx.take(pages, fin_idx, B['financials'])

    offer_idx = pdfx.dedupe(S('the_offer') + S('objects')[:40] +
                            F(r'shareholding pattern|pre-Offer|pre-Issue|weighted average|cost of acquisition|preferential allotment|private placement|Promoter',
                              S('capital_structure'))[:35] +
                            F(r'related party|Offer for Sale|Objects of the Offer|weighted average cost|Selling Shareholder', S('summary')))
    packs['offer'] = pdfx.take(pages, offer_idx, B['offer'])

    gov_idx = pdfx.dedupe(S('litigation')[:30] + S('general_information')[:12] + S('risk_factors')[:28] +
                          F(_RATING_RX, S('indebtedness') + S('mdna') + S('business') + S('risk_factors'))[:8] +
                          F(r'Key Audit Matter|qualification|emphasis of matter', S('restated_financials'))[:4] +
                          F(r'related party', S('risk_factors') + S('summary'))[:6])
    packs['governance'] = pdfx.take(pages, gov_idx, B['governance'])
    return packs


def extract(state: dict) -> dict:
    pdf = state['pdf']
    pages = pdfx.load_pages(pdf['pages_path'])
    dap_pages = pdfx.load_pages(pdf['dap_pages_path']) if pdf.get('dap_pages_path') else None
    sections = pdfx.find_sections(pages)
    packs = build_packs(pages, sections, dap_pages)

    extracts: dict[str, dict] = {}
    usage_items = []
    company = state['company']
    for name, schema in PACK_SCHEMAS.items():
        text_ = packs.get(name) or ''
        if len(text_) < 500:
            extracts[name] = {'not_found': [f'no text located for pack {name}'], '_empty': True}
            continue
        t0 = time.time()
        user = (f"COMPANY: {company.get('name')}\nDRHP LISTED: {company.get('report_date')}\n"
                f"TASK: {prompts.PACK_INSTRUCTIONS[name]}\n\nDRHP TEXT:\n{text_}")
        try:
            obj, usage = llm.structured(llm.fast(temperature=0.1), schema, prompts.SYSTEM_EXTRACT, user)
            extracts[name] = obj.model_dump()
        except Exception as e:  # noqa: BLE001
            logger.error(f'extract pack {name} failed: {e}')
            extracts[name] = {'not_found': [f'extraction failed: {str(e)[:200]}'], '_error': str(e)[:500]}
            usage = {}
        usage_items.append(dict(usage, step=f'extract:{name}', ms=int((time.time() - t0) * 1000),
                                model=cfg.FAST_MODEL, chars=len(text_)))

    # Do not carry on with hollow inputs: a failed business pack or three failed
    # packs means the model service is unhealthy; fail the run so it is retried.
    failed = [k for k, v in extracts.items() if v.get('_error')]
    if 'business' in failed or len(failed) >= 3:
        raise RuntimeError(f"extraction failed for packs {failed}: " + (extracts[failed[0]].get('_error') or '')[:200])

    warnings = list(state.get('warnings') or [])
    if failed:
        warnings.append(f"extraction failed for packs: {', '.join(failed)}")
    missing = [k for k in ('business', 'risk_factors', 'basis_for_offer_price', 'objects', 'capital_structure')
               if k not in sections]
    if missing:
        warnings.append(f"sections not located in DRHP: {', '.join(missing)}")
    return {'sections': {k: {'start': v['start'] + 1, 'end': v['end'], 'source': v['source']} for k, v in sections.items()},
            'extracts': extracts, 'warnings': warnings, '_usage': usage_items}
