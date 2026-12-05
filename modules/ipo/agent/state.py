"""LangGraph state for one filing run.

Bulky text (page texts) is kept OUT of the state and referenced by path so
checkpoints stay small; nodes load pages through `pdfx.load_pages(state)`.
"""
from typing import Any, TypedDict


class AgentState(TypedDict, total=False):
    filing_id: int
    attempt: int
    triggered_by: str
    thread_id: str
    filing: dict[str, Any]          # snapshot of the drhp_filings row
    company: dict[str, Any]         # name, key, pipeline facts, earlier attempts
    regen: dict[str, Any] | None    # prior two-pager + the review that asked for a redo

    pdf: dict[str, Any]             # path, pages_path, sha256, bytes, pages, urls
    sections: dict[str, Any]        # canonical key -> {start, end}
    extracts: dict[str, Any]        # pack name -> extraction JSON
    memory: dict[str, Any]          # lessons by kind/section, exemplars, prior reviews
    plan: dict[str, Any]
    research: dict[str, Any]
    analysis: dict[str, Any]        # findings + screen
    brief: dict[str, Any]           # page1 + page2 (+ derived_fields)
    quality: dict[str, Any]         # checks, issues, revision counters
    render: dict[str, Any]          # pdf_path, md_path, page_count
    stored: dict[str, Any]          # two_pager_id, version, s3 urls

    warnings: list[str]
    trace: list[dict[str, Any]]     # per-node timing + token usage
