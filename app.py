"""Niveshaay IPO Dashboard — Flask app.

Modules (under `modules/`):
  - auth         : OTP login, decorators (login_required, access_required)
  - ipo          : IPO dashboard (analyst workflow, admin panel, DRHP filings)
                   + ipo/agent: LangGraph DRHP research agent (two-pager briefs, reviews, lessons)
  - common       : shared base.html, login.html, verify_otp.html, access_denied.html

Each module registers a Flask blueprint and ships its own templates/services.
DB: `niveshaay_dash` with schemas `universal` (users) and `ipo`
(+ `ipo_agent` for the agent's LangGraph checkpoints).
"""
import os
import logging
from datetime import timedelta

from flask import Flask, g, request, session

from database import init_db, get_session
import config

# Module blueprints
from modules.auth.routes import bp as auth_bp
from modules.auth.models import User
from modules.ipo.routes import bp as ipo_bp
from modules.ipo.agent.routes import bp as ipo_agent_bp


logging.basicConfig(level=logging.WARNING)
logger = logging.getLogger(__name__)


def create_app() -> Flask:
    app = Flask(
        __name__,
        # The ipo blueprint adds its own template folder via
        # `template_folder=...`; here we set the project-wide default to the
        # `modules/common/templates` folder.
        template_folder='modules/common/templates',
        static_folder='static',
    )
    app.config['MAX_CONTENT_LENGTH'] = config.MAX_CONTENT_LENGTH
    app.secret_key = os.environ.get('FLASK_SECRET_KEY', '')
    app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(days=7)

    # Filter: convert UTC -> IST for display
    @app.template_filter('ist')
    def to_ist(dt):
        if dt is None:
            return ""
        return (dt + timedelta(hours=5, minutes=30)).strftime('%Y-%m-%d %H:%M')

    @app.before_request
    def check_htmx():
        g.htmx_request = 'HX-Request' in request.headers

    @app.before_request
    def refresh_user_access():
        """Pull fresh access flags from `universal.users` on every request so
        DB changes (admin toggling access_*) take effect immediately — no need
        for the user to log out and back in. If the user has been deleted,
        clear the session."""
        if not session.get('logged_in'):
            return
        # Skip static + auth routes to keep them cheap and avoid loops.
        path = request.path or ''
        if (path.startswith('/static') or path.startswith('/logout')
                or path.startswith('/verify_otp')):
            return
        email = session.get('user_email')
        if not email:
            return
        db = get_session()
        try:
            u = db.query(User).filter_by(email=email).first()
            if u is None:
                session.clear()
                return
            session['user_is_admin'] = bool(u.is_admin)
            session['user_access_ipo'] = bool(u.access_ipo)
            session['user_role'] = u.role
            session['user_name'] = u.username
        finally:
            db.close()

    @app.context_processor
    def inject_htmx():
        return dict(htmx_request=getattr(g, 'htmx_request', False))

    # Verify DB schemas exist (the actual tables are managed by migrate_db.py)
    init_db()

    # Register blueprints
    app.register_blueprint(auth_bp)
    app.register_blueprint(ipo_bp)
    app.register_blueprint(ipo_agent_bp)

    # Ensure upload folders exist
    os.makedirs(config.UPLOAD_FOLDER, exist_ok=True)

    # IPO DRHP agent: tables for filings / two-pagers / reviews / lessons, and the
    # tick that follows n8n's SEBI scrape (10:20 + 17:20 IST, hourly sweep).
    # Disable with IPO_AGENT_ENABLED=false or IPO_AGENT_SCHEDULER_ENABLED=false.
    from modules.ipo.agent import config as _ipo_agent_cfg
    if _ipo_agent_cfg.ENABLED:
        from modules.ipo.agent.models import ensure_tables as _ensure_ipo_agent_tables
        _ensure_ipo_agent_tables()
        from modules.ipo.agent.scheduler import start_scheduler as _start_ipo_agent_scheduler
        _start_ipo_agent_scheduler()

    return app


app = create_app()


if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5001))
    app.run(debug=True, host='0.0.0.0', port=port)
