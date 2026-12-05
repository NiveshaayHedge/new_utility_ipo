from datetime import datetime

from flask import Blueprint, render_template, request, redirect, url_for, session

from database import get_session
from modules.auth.models import User
from modules.auth import service as auth_service

bp = Blueprint('auth', __name__)


def _landing_url():
    """IPO Dashboard for users with IPO access; otherwise the no-access page."""
    if session.get('user_access_ipo'):
        return url_for('ipo.home')
    return url_for('auth.no_access')


@bp.route('/')
def index():
    if session.get('logged_in'):
        return redirect(_landing_url())
    return redirect(url_for('auth.login'))


@bp.route('/no-access')
def no_access():
    """Shown when a logged-in user has zero section access."""
    return render_template('access_denied.html', section='Any Section'), 403


@bp.route('/login', methods=['GET', 'POST'])
def login():
    if session.get('logged_in'):
        return redirect(_landing_url())

    if request.method == 'POST':
        email = request.form.get('email', '').strip().lower()
        db = get_session()
        try:
            user = db.query(User).filter_by(email=email).first()
            if not user:
                return render_template('login.html', error="Email not found or unauthorized.")

            otp = auth_service.generate_otp()
            if auth_service.send_otp_email(user.email, otp):
                session['otp'] = otp
                session['otp_email'] = user.email
                session['otp_time'] = datetime.utcnow().timestamp()
                return redirect(url_for('auth.verify_otp'))
            return render_template('login.html', error="Failed to send OTP. Try again later.")
        finally:
            db.close()

    return render_template('login.html')


@bp.route('/verify_otp', methods=['GET', 'POST'])
def verify_otp():
    if session.get('logged_in'):
        return redirect(_landing_url())
    if not session.get('otp_email'):
        return redirect(url_for('auth.login'))

    if request.method == 'POST':
        user_otp = request.form.get('otp', '').strip()
        saved_otp = session.get('otp')
        otp_time = session.get('otp_time', 0)

        import config
        if datetime.utcnow().timestamp() - otp_time > config.OTP_VALID_SECS:
            return render_template('verify_otp.html', error="OTP expired. Please login again.")

        if user_otp != saved_otp:
            return render_template('verify_otp.html', error="Invalid OTP. Please try again.")

        db = get_session()
        try:
            user = db.query(User).filter_by(email=session.get('otp_email')).first()
            if user:
                session['user_id'] = user.id
                session['user_name'] = user.username
                session['user_email'] = user.email
                session['user_role'] = user.role
                session['user_is_admin'] = bool(user.is_admin)
                session['user_access_ipo'] = bool(user.access_ipo)
            else:
                session['user_email'] = session.get('otp_email')
        finally:
            db.close()

        session.pop('otp', None)
        session.pop('otp_time', None)
        session.permanent = True
        session['logged_in'] = True
        return redirect(_landing_url())

    return render_template('verify_otp.html')


@bp.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('auth.login'))
