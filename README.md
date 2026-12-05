# new_utility_ipo

Niveshaay **IPO Dashboard** — the IPO section split out of `new_utility` as its own Flask app.

- `modules/ipo` — IPO dashboard (analyst workflow, admin panel, DRHP filings, listed IPOs)
- `modules/ipo/agent` — LangGraph DRHP research agent (two-pager briefs, reviews, lessons)
- `modules/auth` — OTP login + access decorators (users in `universal.users`, needs `access_ipo`)
- `modules/common` — shared `base.html`, login, OTP and access-denied pages

Run locally: create `.env` (never commit it), `pip install -r requirements.txt`, `python app.py`,
then open http://127.0.0.1:5001. Deployment: see `DEPLOY.md`.
