"""Status history for applications, and the progress numbers built from it.

Each application stores `status_history`: a list of {status, changed_at, source}, where
source is "created" (the status the application was saved with) or "changed" (a later move).
Only "changed" entries are real reply dates: an application saved straight as "Interview"
records when the user logged it, not when the employer replied.
"""

from datetime import date, datetime, timedelta, timezone

from django.utils import timezone as django_timezone


RESPONDED_STATUSES = ('Interview', 'Offer', 'Rejected')
INTERVIEW_STATUSES = ('Interview', 'Offer')


def history_entry(status, when, source):
    return {'status': status, 'changed_at': when, 'source': source}


def initial_history(status, when):
    return [history_entry(status, when, 'created')]


def status_change_push(old_status, new_status, when):
    """MongoDB $push for a status change, or None when the status did not change."""
    if not new_status or new_status == old_status:
        return None
    return {'status_history': history_entry(new_status, when, 'changed')}


def _local_date(value):
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)  # MongoDB stores UTC.
        return django_timezone.localtime(value).date()
    if isinstance(value, date):
        return value
    if isinstance(value, str) and value:
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None


def timeline(application):
    """Steps to show on the edit page: [{status, date or None, note}], oldest first."""
    steps = [{'status': 'Applied', 'date': _local_date(application.get('date_applied')), 'note': ''}]
    history = application.get('status_history') or []
    for entry in history:
        if entry.get('source') == 'created' and entry.get('status') == 'Applied':
            continue  # Already shown as the first step, with the date the user entered.
        note = 'when it was added' if entry.get('source') == 'created' else ''
        steps.append({'status': entry.get('status'), 'date': _local_date(entry.get('changed_at')), 'note': note})
    current = application.get('status')
    if not history and current and current != 'Applied':
        steps.append({'status': current, 'date': None, 'note': 'date not recorded'})
    return steps


def _statuses_reached(application):
    reached = {entry.get('status') for entry in application.get('status_history') or []}
    reached.add(application.get('status'))
    return reached


def _days_to_first_reply(application):
    applied = _local_date(application.get('date_applied'))
    if applied is None:
        return None
    for entry in application.get('status_history') or []:
        if entry.get('source') == 'changed' and entry.get('status') in RESPONDED_STATUSES:
            replied = _local_date(entry.get('changed_at'))
            if replied is not None and replied >= applied:
                return (replied - applied).days
            return None
    return None


def _percent(part, whole):
    return round(100 * part / whole) if whole else None


def progress_stats(applications, today):
    applications = list(applications)
    total = len(applications)
    responded = sum(1 for app in applications if _statuses_reached(app) & set(RESPONDED_STATUSES))
    interviewed = sum(1 for app in applications if _statuses_reached(app) & set(INTERVIEW_STATUSES))
    reply_days = [days for days in map(_days_to_first_reply, applications) if days is not None]
    recent_start = today - timedelta(days=30)
    applied_recently = sum(
        1 for app in applications
        if (applied := _local_date(app.get('date_applied'))) is not None and recent_start < applied <= today
    )
    return {
        'total': total,
        'response_rate': _percent(responded, total),
        'responded': responded,
        'interview_rate': _percent(interviewed, total),
        'interviewed': interviewed,
        'average_reply_days': round(sum(reply_days) / len(reply_days)) if reply_days else None,
        'reply_sample': len(reply_days),
        'applied_last_30_days': applied_recently,
    }
