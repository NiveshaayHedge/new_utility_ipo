"""IPO module-specific email notifications.

Synchronous smtplib (matches the rest of this Flask app). The original IPO
dash used aiosmtplib (async) — we just call SMTP synchronously here.
"""
import logging
import smtplib
from email.message import EmailMessage

import config

logger = logging.getLogger(__name__)

BASE_HTML = """
<!DOCTYPE html>
<html><body style="font-family:'Inter',Arial,sans-serif;background:#f8fafc;margin:0;padding:40px 20px;color:#1e293b;">
<div style="max-width:600px;margin:0 auto;background:#fff;border-radius:16px;padding:40px;border:1px solid #e2e8f0;box-shadow:0 10px 15px -3px rgba(0,0,0,0.05);">
  <h2 style="margin:0 0 25px;color:#0f172a;text-align:center;font-size:24px;">Niveshaay IPO Dashboard</h2>
  <div style="font-size:15px;line-height:1.6;color:#334155;">{content}</div>
  <div style="margin-top:40px;text-align:center;font-size:13px;color:#94a3b8;">&copy; Niveshaay. All rights reserved.</div>
</div></body></html>
"""


def _send(to, subject, text_body, html_body, cc=None):
    """Sync SMTP send. Returns True on success."""
    sender = config.MAIL_DEFAULT_SENDER or config.MAIL_USERNAME
    if not config.MAIL_USERNAME or not config.MAIL_PASSWORD:
        logger.error("Mail credentials missing")
        return False

    msg = EmailMessage()
    msg['Subject'] = subject
    msg['From'] = sender
    msg['To'] = to if isinstance(to, str) else ', '.join(to)
    if cc:
        msg['Cc'] = cc if isinstance(cc, str) else ', '.join(cc)
    msg.set_content(text_body)
    msg.add_alternative(html_body, subtype='html')

    recipients = ([to] if isinstance(to, str) else list(to))
    if cc:
        recipients += ([cc] if isinstance(cc, str) else list(cc))

    try:
        with smtplib.SMTP(config.MAIL_SERVER, config.MAIL_PORT) as server:
            server.ehlo()
            if config.MAIL_USE_TLS:
                server.starttls()
            server.login(config.MAIL_USERNAME, config.MAIL_PASSWORD)
            server.sendmail(sender, recipients, msg.as_string())
        return True
    except Exception as e:
        logger.error(f"send mail failed -> {to}: {e}")
        return False


def send_assignment_email(recipient_email, company_name, analyst_name):
    if not recipient_email:
        return False
    subject = f"Action Required: New IPO Assignment - {company_name}"
    text_body = (
        f"Hello {analyst_name},\n\n"
        f"You have been assigned to research: {company_name}\n"
        f"Status: Under Research\n\n"
        f"Please log in to start your research."
    )
    html_body = BASE_HTML.replace('{content}', f"""
        <p>Hello <strong>{analyst_name}</strong>,</p>
        <p>You have been assigned to research a new IPO:</p>
        <div style="background:#f1f5f9;border-left:4px solid #10b981;padding:15px 20px;margin:20px 0;border-radius:4px;">
            <strong>Company:</strong> {company_name}<br>
            <strong>Status:</strong> Under Research
        </div>
        <p>Please log in to the dashboard to upload your findings.</p>
    """)
    return _send(recipient_email, subject, text_body, html_body)


def send_mywork_update_notification(company, analyst, analyst_decision, research_pdf_url=None):
    recipients = [
        "shristi.jain@niveshaay.com",
        "meet.katrodiya@niveshaay.com",
        "dolly.choudhary@niveshaay.com",
        "chandresh.malpani@niveshaay.com",
    ]
    subject = f"My IPO Updated: {company} by {analyst}"
    text_body = (
        f"Hello Team,\n\n"
        f"The following IPO entry was updated by {analyst}:\n"
        f"Company: {company}\nAnalyst Decision: {analyst_decision}\n"
    )
    if research_pdf_url:
        text_body += f"\nResearch File: {research_pdf_url}"

    html_extra = f'<p><strong>Research File:</strong> <a href="{research_pdf_url}" style="color:#10b981;">Download PDF</a></p>' if research_pdf_url else ''
    html_body = BASE_HTML.replace('{content}', f"""
        <p>Hello Team,</p>
        <p>The following IPO entry was updated by analyst <strong style="color:#4f46e5;">{analyst}</strong>:</p>
        <div style="background:#f1f5f9;border-left:4px solid #10b981;padding:15px 20px;margin:20px 0;border-radius:4px;">
            <strong>Company:</strong> {company}<br>
            <strong>Decision:</strong> {analyst_decision}
        </div>
        {html_extra}
    """)
    return _send(recipients, subject, text_body, html_body)
