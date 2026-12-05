# Deploying on EasyPanel (or any Docker host)

This project is a single-container Flask app (the Niveshaay **IPO Dashboard**).
The `Dockerfile` at the root builds the image; the container runs gunicorn on
port 5001 by default (or whatever `$PORT` EasyPanel injects).

## Database

The app uses the existing Postgres DB `niveshaay_dash` — the same one the main
`new_utility` app uses. It reads/writes these schemas:

- `universal` — `users` (login + the `access_ipo` / `is_admin` flags)
- `ipo` — IPO dashboard tables and the DRHP agent's tables (created at startup
  with `IF NOT EXISTS` when `IPO_AGENT_ENABLED` is on)
- `ipo_agent` — LangGraph checkpoints for the DRHP agent

Nothing is ever dropped. If the database already serves `new_utility`, there is
nothing to set up. For a brand-new database, run `migrate_db.py` **once**
(idempotent: `IF NOT EXISTS` everywhere, safe to re-run):

```bash
docker run --rm \
  --env-file .env \
  $(docker build -q .) \
  python migrate_db.py
```

(or shell into the running container and `python migrate_db.py`).

Note: `migrate_db.py` is the shared one-time migration from the main app, so it
also creates the other sections' schemas/tables if they are missing. It never
drops or overwrites anything.

## Environment variables

Set them in `.env` locally, or in the EasyPanel UI (recommended for secrets).

| Var | Example |
|---|---|
| `DB_NAME` | `niveshaay_dash` |
| `DB_USER` | `dbmasteruser` |
| `DB_PASS` | (RDS password) |
| `DB_HOST` | `…rds.amazonaws.com` |
| `DB_PORT` | `5432` |
| `MAIL_SERVER`, `MAIL_PORT`, `MAIL_USE_TLS` | Outlook/O365 SMTP (login OTP + IPO mails) |
| `MAIL_USERNAME`, `MAIL_PASSWORD`, `MAIL_DEFAULT_SENDER` | Mailbox creds |
| `FLASK_SECRET_KEY` | Session signing key — REQUIRED, use a long random string |
| `GEMINI_API_KEY` | Google Gemini |
| `GEMINI_MODEL` | Default Gemini model |
| `S3_ENDPOINT_URL`, `S3_BUCKET_NAME` | IPO file uploads + agent two-pagers |
| `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_REGION` | S3 credentials |
| `OTP_VALID_SECS`, `MAX_OTP_ATTEMPTS` | Optional, defaults 600/5 |
| `IPO_AGENT_ENABLED` | Optional, default `true` — DRHP research agent (tables, routes, Status-tab column) |
| `IPO_AGENT_SCHEDULER_ENABLED` | Optional, default `true` — agent ticks at 10:20 & 17:20 IST + hourly sweep at :45 |
| `IPO_AGENT_START_DATE` | Optional, default `2026-09-11` — only DRHPs listed on/after this date are processed |
| `IPO_AGENT_MODEL` / `IPO_AGENT_FAST_MODEL` | Optional — Gemini models for judgement / extraction (defaults: `GEMINI_MODEL`, `gemini-3.8-flash`) |
| `IPO_AGENT_EMBED_MODEL`, `IPO_AGENT_LLM_TIMEOUT`, `IPO_AGENT_MAX_ATTEMPTS` | Optional agent tuning |

**Running next to `new_utility`:** both apps share the same DB, and both start
the DRHP agent scheduler unless told not to. The scheduler is guarded by a
Postgres advisory lock, so two copies won't process the same filing at once,
but you normally want only ONE app running the agent — set
`IPO_AGENT_SCHEDULER_ENABLED=false` on the other one.

## EasyPanel steps

1. New project → "App from Dockerfile".
2. Point it at the `NiveshaayHedge/new_utility_ipo` git repo.
3. Set the env vars listed above.
4. Set the exposed port to **5001** (or leave EasyPanel's `$PORT`, the app honours it).
5. Deploy. First boot will start gunicorn; check logs.

## Notes

- `gunicorn --workers 1 --threads 8`: the agent scheduler and its background
  runs live in-process, so keep a single worker.
- `static/uploads/` is created at startup (the IPO files themselves live in S3).
- The IPO agent (`modules/ipo/agent/`) downloads DRHPs into `.cache/ipo_agent/`
  (ephemeral is fine; raw PDFs are also cached in S3 under `drhp-source/`) and
  writes briefs to S3 under `two-pagers/`. LangGraph checkpoints live in the
  Postgres schema `ipo_agent`. One brief takes roughly 8-10 minutes and ~20 LLM
  calls; runs are sequential and guarded by a Postgres advisory lock.
  Dev commands: `python -m modules.ipo.agent.cli detect | queue | run <filing_id> | tick`.
