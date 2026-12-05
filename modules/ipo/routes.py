import io
import logging
from datetime import datetime

import pandas as pd
from flask import Blueprint, render_template, request, jsonify, redirect, url_for, session

from modules.auth.decorators import access_required
from modules.ipo import service as ipo_service
from modules.ipo import status_service as ipo_status
from modules.ipo import s3 as ipo_s3
from modules.ipo import mail as ipo_mail

logger = logging.getLogger(__name__)
bp = Blueprint('ipo', __name__, url_prefix='/ipo',
               template_folder='templates', static_folder='static')


# ============ PAGE ROUTES ============

@bp.route('/')
@access_required('ipo')
def home():
    """The single IPO list: per-company status with filters, the agent's verdict
    and its two-pager (the former All IPOs and IPO Status tabs, merged)."""
    return render_template(
        'ipo/status.html',
        active_page='index',
        list_mode='active',
        user=session.get('user_name'),
        role=session.get('user_role'),
    )


@bp.route('/listed')
@access_required('ipo')
def listed_page():
    """IPOs already listed on the market (rows marked 'IPO Released' on the Admin Panel)."""
    return render_template(
        'ipo/status.html',
        active_page='listed',
        list_mode='listed',
        user=session.get('user_name'),
        role=session.get('user_role'),
    )


@bp.route('/my-ipo')
@access_required('ipo')
def my_ipo():
    return render_template(
        'ipo/my_ipo.html',
        active_page='my_ipo',
        user=session.get('user_name'),
        role=session.get('user_role'),
    )


@bp.route('/status')
@access_required('ipo')
def status_page():
    """Old bookmark: the status view is now the home tab."""
    return redirect(url_for('ipo.home'))


@bp.route('/admin')
@access_required('ipo')
def admin():
    if not session.get('user_is_admin') and (session.get('user_role') or '').lower() != 'admin':
        return redirect(url_for('ipo.home'))
    return render_template(
        'ipo/admin.html',
        active_page='admin',
        user=session.get('user_name'),
        role=session.get('user_role'),
    )


# ============ API ROUTES ============

@bp.route('/api/stocks')
@access_required('ipo')
def api_stocks():
    return jsonify({'data': ipo_service.reload_data()})


@bp.route('/api/users')
@access_required('ipo')
def api_users():
    return jsonify({'data': ipo_service.list_users()})


@bp.route('/api/status')
@access_required('ipo')
def api_status():
    try:
        return jsonify(ipo_status.status_payload())
    except Exception as e:
        logger.error(f"IPO status build failed: {e}", exc_info=True)
        return jsonify({'error': 'Failed to build IPO status'}), 500


@bp.route('/api/admin/update', methods=['POST'])
@access_required('ipo')
def api_admin_update():
    if not session.get('user_is_admin'):
        return jsonify({'error': 'Forbidden'}), 403

    try:
        body = request.get_json(silent=True) or {}
        company_name = body.get('ipo_id')
        analyst_name = body.get('analyst_id')
        admin_decision = body.get('admin_decision') or 'Under Research'
        admin_comment = body.get('admin_comment') or '-'
        ipo_released = body.get('ipo_released_status', False)
        if isinstance(ipo_released, str):
            ipo_released = ipo_released.lower() in ('true', '1', 'yes')

        ipo_service.admin_update_report(
            company=company_name,
            analyst=analyst_name,
            admin_decision=admin_decision,
            admin_comment=admin_comment,
            ipo_released_status=ipo_released,
        )

        analyst_email = ipo_service.get_user_email_by_name(analyst_name) if analyst_name else None
        email_note = ''
        if analyst_email:
            if ipo_mail.send_assignment_email(analyst_email, company_name, analyst_name):
                email_note = f" Email sent to {analyst_email}."
            else:
                email_note = " Email failed to send."
        else:
            email_note = " Analyst found, but no email on file." if analyst_name else ''

        return jsonify({'message': f"Successfully assigned {analyst_name} to {company_name}.{email_note}"})
    except Exception as e:
        logger.error(f"admin update error: {e}", exc_info=True)
        return jsonify({'error': str(e)}), 500


def _parse_date(s):
    for fmt in ('%b %d, %Y', '%y-%m-%d', '%Y-%m-%d', '%d-%b-%Y'):
        try:
            return datetime.strptime(str(s).strip(), fmt).date()
        except ValueError:
            continue
    raise ValueError(f"Date format not recognized: {s}")


@bp.route('/api/admin/upload-sebi-csv', methods=['POST'])
@access_required('ipo')
def api_admin_upload_sebi_csv():
    if not session.get('user_is_admin'):
        return jsonify({'error': 'Forbidden'}), 403

    file = request.files.get('file')
    if not file or not file.filename:
        return jsonify({'error': 'No file provided'}), 400

    try:
        df = pd.read_csv(io.BytesIO(file.read()))
        if 'Status' not in df.columns:
            return jsonify({'error': "CSV must contain a 'Status' column"}), 400

        sebi_df = df[df['Status'].str.contains('SEBI approval received', case=False, na=False)]
        rows_to_insert = []
        for _, row in sebi_df.iterrows():
            company = str(row.get('Company', '')).strip()
            date_text = str(row.get('Last Updated', '')).strip()
            if not company or not date_text or date_text == 'nan':
                continue
            try:
                report_date = _parse_date(date_text)
            except Exception as e:
                logger.warning(f"Skipping {company} (bad date '{date_text}'): {e}")
                continue
            rows_to_insert.append((
                report_date, company, None, 'SEBI Approved',
                'Not Assigned yet', None, 'Not Decided Yet', None,
            ))

        if not rows_to_insert:
            return jsonify({'message': 'No valid SEBI approved rows found to insert.', 'inserted': 0})

        ipo_service.insert_sebi_rows(rows_to_insert)
        return jsonify({
            'message': f"Successfully processed CSV. Attempted to insert {len(rows_to_insert)} rows (duplicates ignored).",
            'inserted': len(rows_to_insert),
        })
    except Exception as e:
        logger.error(f"upload SEBI CSV error: {e}", exc_info=True)
        return jsonify({'error': str(e)}), 500


@bp.route('/api/mywork/update', methods=['POST'])
@access_required('ipo')
def api_mywork_update():
    username = session.get('user_name')
    if not username:
        return jsonify({'error': 'User not found'}), 404

    company = request.form.get('ipo_id')
    analyst_decision = request.form.get('analyst_decision')
    analyst_view = request.form.get('analyst_view')
    research_file = request.files.get('research_file')

    research_pdf_url = None
    if research_file and research_file.filename:
        try:
            research_pdf_url = ipo_s3.upload_file(research_file, folder='research')
        except Exception as e:
            logger.error(f"S3 upload failed: {e}")
            return jsonify({'error': 'File upload to storage failed.'}), 500

    try:
        result = ipo_service.mywork_update(
            company=company,
            username=username,
            analyst_decision=analyst_decision,
            analyst_view=analyst_view,
            research_pdf_url=research_pdf_url,
        )
        if not result:
            return jsonify({'error': 'Record not found after update.'}), 404

        ipo_mail.send_mywork_update_notification(
            company=company,
            analyst=username,
            analyst_decision=analyst_decision,
            research_pdf_url=research_pdf_url,
        )
        return jsonify(result)
    except Exception as e:
        logger.error(f"mywork update failed: {e}")
        return jsonify({'error': 'Database update failed.'}), 500


@bp.route('/api/mywork/entries')
@access_required('ipo')
def api_mywork_entries():
    username = session.get('user_name')
    if not username:
        return jsonify([]), 404
    return jsonify(ipo_service.mywork_entries(username))
