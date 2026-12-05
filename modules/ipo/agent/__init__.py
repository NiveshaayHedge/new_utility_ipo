"""IPO DRHP research agent (LangChain + LangGraph).

Watches `ipo.company_reports` for new DRHP filings inserted by n8n, downloads
the filing from SEBI, researches it with the Niveshaay screening framework
(13 mental models) and writes a two-page Company Brief to S3. Reviewers
approve or reject each brief; rejections and approvals are distilled into
typed "lessons" that steer future runs.

Layout:
  config.py     settings (models, schedule, S3 prefixes, limits)
  models.py     SQLAlchemy tables + ensure_tables()
  schemas.py    Pydantic schemas for every LLM output and the brief itself
  state.py      LangGraph state
  llm.py        Gemini wrappers (structured output, grounded search, usage)
  sebi.py       SEBI page -> PDF resolution + resumable download
  pdfx.py       page text, section detection, targeted page selection
  prompts.py    the framework + format as prompt text (versioned)
  detector.py   new-DRHP detection, eligibility, claim/lease, retries
  memory.py     lessons + exemplar retrieval, lesson distillation
  nodes/        one file per graph node
  graph.py      graph assembly + run_filing()
  render.py     brief JSON -> two-page PDF + markdown
  feedback.py   review handling (approve/reject/regenerate)
  scheduler.py  APScheduler tick + advisory lock
  routes.py     Flask blueprint `ipo_agent`: Two-Pagers page + list/detail/review JSON
  cli.py        dev commands: detect | run | tick | render
"""
