"""Agent settings. Everything tunable lives here and reads from the environment."""
import os
from datetime import date
from urllib.parse import quote_plus

import config as app_config

ENABLED = os.environ.get('IPO_AGENT_ENABLED', 'true').lower() == 'true'
SCHEDULER_ENABLED = os.environ.get('IPO_AGENT_SCHEDULER_ENABLED', 'true').lower() == 'true'

# Only DRHPs listed on/after this date are picked up. Older ones are ignored
# until a backfill policy is decided.
START_DATE = date.fromisoformat(os.environ.get('IPO_AGENT_START_DATE', '2026-09-11'))

GEMINI_API_KEY = os.environ.get('GEMINI_API_KEY', '')
PRO_MODEL = os.environ.get('IPO_AGENT_MODEL') or os.environ.get('GEMINI_MODEL', 'gemini-3.1-pro-preview')
FAST_MODEL = os.environ.get('IPO_AGENT_FAST_MODEL', 'gemini-3.8-flash')
LLM_TIMEOUT_S = int(os.environ.get('IPO_AGENT_LLM_TIMEOUT', 300))
LLM_TEMPERATURE = 0.2

MAX_ATTEMPTS = int(os.environ.get('IPO_AGENT_MAX_ATTEMPTS', 3))
RETRY_DELAY_MIN = 30           # minutes before an automatic retry
STALE_LEASE_HOURS = 2          # a 'processing' lease older than this is recovered
ADVISORY_LOCK_KEY = 728394652  # distinct from the delivery scheduler's key

# Schedule (IST). n8n scrapes SEBI at 10:00 and 17:00; we follow 20 minutes later
# and also sweep hourly as a safety net.
CRON_HOURS = (10, 17)
CRON_MINUTE = 20
SWEEP_MINUTE = 45

S3_BUCKET = app_config.S3_BUCKET_NAME
S3_PREFIX_REPORTS = 'two-pagers'
S3_PREFIX_SOURCE = 'drhp-source'

CACHE_DIR = os.path.join(app_config.BASE_DIR, '.cache', 'ipo_agent')

CHECKPOINT_SCHEMA = 'ipo_agent'
CHECKPOINT_DSN = (
    f"postgresql://{app_config.DB_USER}:{quote_plus(app_config.DB_PASS)}"
    f"@{app_config.DB_HOST}:{app_config.DB_PORT}/{app_config.DB_NAME}"
    f"?options=-csearch_path%3D{CHECKPOINT_SCHEMA}"
)

SEBI_HEADERS = {
    'User-Agent': ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
                   '(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'),
    'Accept': 'text/html,application/xhtml+xml,application/pdf,*/*;q=0.8',
    'Referer': 'https://www.sebi.gov.in/',
}
DOWNLOAD_ATTEMPTS = 8
DOWNLOAD_TIMEOUT_S = 240

# Character budgets per extraction pack (~4 chars per token).
PACK_CHARS = {
    'business': 260_000,
    'customers': 160_000,
    'market': 220_000,
    'financials': 260_000,
    'offer': 220_000,
    'governance': 200_000,
}
MAX_GROUNDED_QUERIES = 5
MAX_QUALITY_REVISIONS = 1
MAX_TIGHTEN_PASSES = 1

# Memory: retrieval caps, semantic search, scoring and effectiveness thresholds.
LESSON_CAPS = {'global': 14, 'industry': 8, 'company': 6, 'section': 5, 'semantic': 8}
EXEMPLAR_COUNT = 2
EMBED_MODEL = os.environ.get('IPO_AGENT_EMBED_MODEL', 'gemini-embedding-001')
EMBED_DIMS = 768
SEMANTIC_MIN_SIMILARITY = 0.40
LESSON_HALF_LIFE_DAYS = 180        # confidence decays toward half after this long unconfirmed
LESSON_DEACTIVATE_BELOW = 0.20     # once applied >= 3 times
PROFILE_REVIEW_WINDOW = 40         # reviews synthesised into the reviewer profile

REVIEW_TAGS = [
    'missing_research', 'wrong_number', 'wrong_period', 'unsupported_claim',
    'missing_source', 'structure', 'writing_style', 'verdict', 'too_long',
    'missing_section', 'wrong_emphasis', 'other',
]
