"""Pydantic schemas for every LLM output and for the brief itself.

Kept shallow (lists of flat rows, no dicts) because Gemini's structured-output
schema support dislikes free-form objects. Section keys s01..s17 follow the
Company Brief numbering; 'screen' is the verdict block.
"""
from typing import Literal, Optional

from pydantic import BaseModel, Field

SECTION_LABELS = {
    's01': 'The company in one line',
    's02': 'What you actually make or do',
    's03': 'How you make money',
    's04': 'Revenue split',
    's05': 'Where you make it',
    's06': 'Your customers',
    's07': 'Your market position',
    's08': 'Who else does this',
    's09': 'Three years and the latest period',
    's10': 'Margin moves over 300 bps',
    's11': 'Forward visibility',
    's12': 'Promoters and shareholding',
    's13': 'The offer',
    's14': 'Credit ratings, last 24 months',
    's15': 'Three biggest risks',
    's16': 'Legal, regulatory and related-party',
    's17': 'Status and contacts',
    'screen': 'Screen verdict',
}

MOAT_VERDICTS = ('High', 'Medium', 'Low', 'Unclear')
ACTION_VERDICTS = ('TOP PRIORITY', 'HIGH PRIORITY', 'STRONG FIT', 'Second tier',
                   'NEEDS REVIEW', 'Skip', 'AVOID')
LESSON_KINDS = ('research_check', 'content_rule', 'style_rule', 'verdict_calibration', 'quality_check')


# ── Shared rows ─────────────────────────────────────────────────────────────

class RevenueSplitRow(BaseModel):
    segment: str
    prev_year_rs_cr: str = ''
    prev_year_pct: str = ''
    latest_year_rs_cr: str = ''
    latest_year_pct: str = ''
    is_trading: bool = False
    source: str = Field('', description="e.g. 'DRHP p.262'")


class PlantRow(BaseModel):
    location: str
    what_it_makes: str = ''
    installed_capacity: str = Field('', description='in the unit the company measures')
    utilisation: str = Field('', description='latest full year, with the year')
    notes: str = Field('', description='captive or unusual: own power, tooling, licence, certification')
    source: str = ''


class MarketClaim(BaseModel):
    claim: str
    exact_scope: str = Field('', description='India/global, by volume/value, which year, total or addressable')
    source: str = Field('', description="report author + date, or 'DRHP p.N'")
    commissioned_by_issuer: str = Field('unknown', description="'yes' | 'no' | 'unknown'")
    page: str = ''


class Competitor(BaseModel):
    name: str
    listed: str = Field('unknown', description="'yes' | 'no' | 'unknown'")
    note: str = ''


class FinRow(BaseModel):
    metric: str
    values: list[str] = Field(description='aligned to the columns; blank string if not disclosed')
    source: str = ''


class MarginMove(BaseModel):
    period: str
    metric: str
    move_bps: str
    mechanism: str = Field('', description="named mechanism, or 'unexplained in DRHP'")
    quantified: str = ''
    source: str = ''


class PeerRow(BaseModel):
    name: str
    revenue: str = ''
    eps: str = ''
    pe: str = ''
    ronw: str = ''
    roce: str = ''
    net_margin: str = ''
    source: str = ''


class ObjectRow(BaseModel):
    object: str
    rs_cr: str = ''
    what_it_buys: str = ''
    deployment_schedule: str = ''
    starts_paying_off: str = Field('', description='year it first produces revenue or saves cost')
    source: str = Field('', description="e.g. 'DRHP p.129'")


class OfsRow(BaseModel):
    seller: str
    rs_cr_or_shares: str = ''
    pct_of_holding: str = ''
    holder_type: str = Field('', description='promoter | investor | other')
    source: str = ''


class CapRow(BaseModel):
    shareholder: str
    pct_pre_issue: str = ''
    holder_type: str = Field('', description='promoter | promoter group | PE/VC | institutional | other')
    year_in: str = ''
    avg_cost_per_share: str = ''
    source: str = ''


class RptRow(BaseModel):
    year: str
    revenue_pct: str = ''
    purchases_pct: str = ''
    other: str = ''
    source: str = ''


class LitigationRow(BaseModel):
    party: str = Field(description='company | promoters | directors | subsidiaries | group')
    kind: str
    count: str = ''
    amount: str = ''
    note: str = ''


class Rating(BaseModel):
    agency: str
    date: str = ''
    rating: str = ''
    outlook: str = ''
    action: str = Field('', description='assigned | reaffirmed | upgraded | downgraded | withdrawn | issuer not co-operating')
    note: str = Field('', description='capacity, concentration, debt, working capital, competitive position remarks')
    url: str = ''
    red_flag: str = ''


class Evidence(BaseModel):
    quote: str
    source: str = Field(description="'DRHP p.N' or a URL")


# ── Extraction packs (fast model) ───────────────────────────────────────────

class BusinessExtract(BaseModel):
    legal_name: str
    one_line: str = Field(description='what it makes, for whom, and the number that gives scale')
    what_it_does: str = Field(description='about 100 words, plain language, where a component sits and what it does')
    how_it_makes_money: str = Field(description='who pays, for what, how often; repeat vs one-off')
    who_sets_price: str = Field(description='company | customer | tender | commodity index, with evidence')
    revenue_drivers: str
    revenue_split_years: list[str]
    revenue_split: list[RevenueSplitRow]
    plants: list[PlantRow]
    captive_or_unusual: str = ''
    industry: str = ''
    focus_sector_match: str = Field('', description='one of: Aerospace & Defence, Power & Energy, Space Tech, Pharma & Healthcare, Chemicals, Consumption, or other')
    export_share: str = ''
    not_found: list[str] = Field(default_factory=list)


class CustomerExtract(BaseModel):
    years: list[str]
    largest_pct: list[str]
    top5_pct: list[str]
    top10_pct: list[str]
    active_customers: list[str]
    top_customers_named: list[str]
    longest_relationship: str = ''
    contract_type: str = Field('', description='long-term contracts vs purchase orders')
    sole_source: str = ''
    concentration_trend_note: str = ''
    insourcing_note: str = Field('', description='could the customer make this in-house?')
    sources: list[str] = Field(default_factory=list)
    not_found: list[str] = Field(default_factory=list)


class MarketExtract(BaseModel):
    industry_report_author: str = ''
    industry_report_commissioned: str = Field('unknown', description="'yes' | 'no' | 'unknown'")
    claims: list[MarketClaim]
    market_size_statement: str = ''
    competitors: list[Competitor]
    differentiation_claim: str = ''
    capacity_crosscheck: str = Field('', description='does implied volume fit disclosed capacity?')
    sources: list[str] = Field(default_factory=list)
    not_found: list[str] = Field(default_factory=list)


class FinancialExtract(BaseModel):
    columns: list[str] = Field(description="e.g. ['FY24','FY25','FY26','three months to 30 June 2026']")
    stub_period_exact: str = Field('', description="exact wording, e.g. 'three months ended 30 June 2026', or 'none'")
    rows: list[FinRow] = Field(description='Revenue from operations, EBITDA, EBITDA margin %, PAT, PAT margin %, RoCE %, RoNW %, Net worth, Total borrowings, Debt/equity, Cash conversion cycle days, Cash from operations')
    other_kpis: list[FinRow] = Field(default_factory=list)
    margin_moves: list[MarginMove] = Field(default_factory=list)
    growth_mechanism_stated: str = ''
    seasonality: str = ''
    order_book: str = ''
    peers: list[PeerRow] = Field(default_factory=list)
    one_offs_and_accounting: str = Field('', description='subsidies/PLI, deferred tax, inventory gains, RPT sales, capitalisation, recognition changes, key audit matters')
    sources: list[str] = Field(default_factory=list)
    not_found: list[str] = Field(default_factory=list)


class OfferExtract(BaseModel):
    total_size: str = ''
    fresh_issue: str = ''
    offer_for_sale: str = ''
    sellers: list[OfsRow] = Field(default_factory=list)
    forced_or_regulatory_selldown: str = ''
    objects: list[ObjectRow] = Field(default_factory=list)
    general_corporate_pct: str = ''
    debt_repayment: str = ''
    cap_table: list[CapRow] = Field(default_factory=list)
    promoter_holding_pct: str = ''
    last_private_round_or_valuation: str = ''
    promoter_avg_cost: str = ''
    related_party: list[RptRow] = Field(default_factory=list)
    sources: list[str] = Field(default_factory=list)
    not_found: list[str] = Field(default_factory=list)


class GovernanceExtract(BaseModel):
    litigation: list[LitigationRow] = Field(default_factory=list)
    tax_demands: str = ''
    promoter_proceedings: str = ''
    roc_or_secretarial: str = ''
    key_audit_matters: str = ''
    auditor_remarks: str = ''
    ratings_in_drhp: list[Rating] = Field(default_factory=list)
    lead_managers: list[str] = Field(default_factory=list)
    drhp_date: str = ''
    compliance_officer_contact: str = ''
    top_risks_derived: list[str] = Field(default_factory=list, description='three, derived from the risk factors, candid')
    sources: list[str] = Field(default_factory=list)
    not_found: list[str] = Field(default_factory=list)


# ── Research ────────────────────────────────────────────────────────────────

class RatingsResearch(BaseModel):
    company_rated: str = Field('unknown', description="'yes' | 'no' | 'unknown'")
    ratings: list[Rating] = Field(default_factory=list)
    red_flags: list[str] = Field(default_factory=list)
    summary: str = ''
    sources: list[str] = Field(default_factory=list)


class PeerResearch(BaseModel):
    peers: list[PeerRow] = Field(default_factory=list)
    note: str = ''
    sources: list[str] = Field(default_factory=list)


class CompetitorResearch(BaseModel):
    competitors: list[Competitor] = Field(default_factory=list)
    others_doing_this: str = Field('', description='how many Indian companies do substantially this, and how big')
    note: str = ''
    sources: list[str] = Field(default_factory=list)


class ResearchPlan(BaseModel):
    run_ratings: bool = True
    run_peers: bool = True
    run_competitors: bool = True
    peer_names: list[str] = Field(default_factory=list)
    competitor_query: str = ''
    extra_checks: list[str] = Field(default_factory=list, description='checks from lessons or from the filing that the analyst must run')
    rationale: str = ''


# ── Analysis ────────────────────────────────────────────────────────────────

class Finding(BaseModel):
    test_id: int = Field(description='1..13 per the mental models')
    title: str
    answer: str
    evidence: list[Evidence] = Field(default_factory=list)
    where_looked: str = Field('', description='sections/pages/sources consulted, even when nothing was found')
    flag: str = Field('none', description="'none' | 'note' | 'red'")


class Screen(BaseModel):
    moat_verdict: Literal['High', 'Medium', 'Low', 'Unclear']
    moat_reason: str
    share_established: bool = Field(description='was a scoped, attributed share position found?')
    action_verdict: Literal['TOP PRIORITY', 'HIGH PRIORITY', 'STRONG FIT', 'Second tier',
                            'NEEDS REVIEW', 'Skip', 'AVOID']
    action_reason: str
    deciding_fact: str = Field('', description='the one fact that decides it when moat and action disagree')
    confidence: Literal['High', 'Medium', 'Low']
    traps_flagged: list[str] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)
    who_can_answer: str = ''


class Analysis(BaseModel):
    findings: list[Finding]
    screen: Screen


# ── The brief ───────────────────────────────────────────────────────────────

class BriefPage1(BaseModel):
    s01_one_line: str
    s02_what_it_does: str
    s03_how_it_makes_money: str
    s04_years: list[str]
    s04_revenue_split: list[RevenueSplitRow]
    s04_note: str = ''
    s05_plants: list[PlantRow]
    s05_note: str = ''
    s06_years: list[str]
    s06_largest: list[str]
    s06_top5: list[str]
    s06_top10: list[str]
    s06_active: list[str]
    s06_source: str = Field('', description="DRHP pages for the concentration table, e.g. 'DRHP p.279, 290'")
    s06_note: str = ''
    s07_claims: list[MarketClaim]
    s07_note: str = ''
    s08_competitors: list[Competitor]
    s08_differentiation: str = ''


class BriefPage2(BaseModel):
    s09_columns: list[str]
    s09_rows: list[FinRow]
    s09_note: str = ''
    s10_margin_moves: list[MarginMove]
    s10_note: str = ''
    s11_forward_visibility: str = ''
    s12_cap_table: list[CapRow]
    s12_last_valuation: str = ''
    s13_offer_summary: str
    s13_objects: list[ObjectRow]
    s13_ofs: list[OfsRow]
    s13_note: str = ''
    s14_ratings: list[Rating]
    s14_note: str = ''
    s15_risks: list[str]
    s15_note: str = ''
    s16_legal: str
    s16_related_party: list[RptRow]
    s17_status: str


class QualityIssue(BaseModel):
    severity: Literal['blocking', 'minor']
    section: str
    issue: str
    fix: str = ''


class QualityReview(BaseModel):
    issues: list[QualityIssue] = Field(default_factory=list)
    overall: str = ''
    passes: bool = True


# ── Lessons ─────────────────────────────────────────────────────────────────

class LessonOp(BaseModel):
    op: Literal['new', 'reinforce', 'supersede', 'deactivate']
    lesson_id: Optional[int] = None
    lesson: str = ''
    kind: str = Field('content_rule', description='research_check | content_rule | style_rule | verdict_calibration | quality_check')
    scope: str = Field('global', description="global | section:<sXX> | industry:<name> | company:<key>")
    section_key: str = ''
    polarity: Literal['do', 'dont'] = 'do'
    reason: str = ''


class Distillation(BaseModel):
    ops: list[LessonOp] = Field(default_factory=list)
    summary: str = ''


class ReviewerProfile(BaseModel):
    """A compact, regenerated picture of how the reviewers want briefs written."""
    summary: str = Field(description='two or three sentences on what this reviewer values')
    style_rules: list[str] = Field(default_factory=list, description='wording, length, tone')
    structure_rules: list[str] = Field(default_factory=list, description='sections, tables, ordering, what to include or drop')
    research_priorities: list[str] = Field(default_factory=list, description='what to check or look up first')
    verdict_calibration: list[str] = Field(default_factory=list, description='how the reviewer weighs evidence into moat/action, incl. where the agent has been too harsh or too generous')
    avoid: list[str] = Field(default_factory=list, description='things that have drawn rejections')
    confidence: Literal['Low', 'Medium', 'High'] = Field(description='how much review evidence this rests on')
