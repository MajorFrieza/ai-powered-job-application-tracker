"""A shared demo account with fictional sample applications, for people trying the app.

Company names and job descriptions are invented. No AI analysis is stored: visitors can run
the real analysis themselves.
"""

from datetime import datetime, timedelta, timezone

from django.conf import settings
from django.contrib.auth import get_user_model
from django.utils import timezone as django_timezone

from applications.history import history_entry

from .models import owner_key_for


def _noon_utc(day):
    return datetime(day.year, day.month, day.day, 4, 0, tzinfo=timezone.utc)  # Noon in Malaysia.


SAMPLE_APPLICATIONS = [
    {
        'company': 'Brightwater Analytics',
        'status_changes': [('Interview', 6)],
        'role': 'Junior Data Analyst',
        'location': 'Kuala Lumpur, Malaysia',
        'job_type': 'Full-time',
        'status': 'Interview',
        'applied_days_ago': 12,
        'deadline_in_days': None,
        'notes': 'Technical interview booked. Revise SQL window functions.',
        'job_description': (
            'Brightwater Analytics is looking for a Junior Data Analyst to join our client reporting team. '
            'You will clean and combine data from several sources, build dashboards in Power BI, and present '
            'weekly findings to account managers.\n\n'
            'Requirements:\n'
            '- Degree in statistics, computer science, or a related field\n'
            '- Strong SQL, including joins and window functions\n'
            '- Experience with Excel and one BI tool\n'
            '- Clear written and spoken English\n\n'
            'Nice to have: Python (pandas), experience with retail data.\n'
            'This is a hybrid role with three office days a week. Salary is not stated.'
        ),
    },
    {
        'company': 'Kestrel Health',
        'status_changes': [],
        'role': 'Software Engineer Intern',
        'location': 'Remote',
        'job_type': 'Internship',
        'status': 'Applied',
        'applied_days_ago': 5,
        'deadline_in_days': 5,
        'notes': '',
        'job_description': (
            'Kestrel Health builds appointment software for small clinics. Our 6-month interns work on real '
            'features in our Django and React codebase, with a mentor and weekly code reviews.\n\n'
            'You will:\n'
            '- Fix bugs and ship small features end to end\n'
            '- Write tests for the code you change\n'
            '- Take part in on-call shadowing for one week\n\n'
            'You have: some Python or JavaScript experience, Git basics, and curiosity about healthcare. '
            'Applications close two weeks after posting.'
        ),
    },
    {
        'company': 'Lumen Robotics',
        'status_changes': [],
        'role': 'Backend Developer',
        'location': 'Penang, Malaysia',
        'job_type': 'Full-time',
        'status': 'Applied',
        'applied_days_ago': 20,
        'deadline_in_days': -3,
        'notes': 'Applied late. Follow up with the recruiter if no reply.',
        'job_description': '',
    },
    {
        'company': 'Harbor & Pine Studio',
        'status_changes': [('Interview', 7), ('Offer', 21)],
        'role': 'Frontend Developer',
        'location': 'Kuching, Sarawak',
        'job_type': 'Contract',
        'status': 'Offer',
        'applied_days_ago': 34,
        'deadline_in_days': None,
        'notes': 'Offer received. Reply by Friday.',
        'job_description': '',
    },
    {
        'company': 'Quillstack',
        'status_changes': [('Interview', 5), ('Rejected', 13)],
        'role': 'QA Engineer',
        'location': 'Singapore',
        'job_type': 'Full-time',
        'status': 'Rejected',
        'applied_days_ago': 41,
        'deadline_in_days': -20,
        'notes': 'Rejected after the take-home test. Ask for feedback.',
        'job_description': '',
    },
    {
        'company': 'Tidewater Logistics',
        'status_changes': [],
        'role': 'IT Support Specialist',
        'location': 'Johor Bahru, Malaysia',
        'job_type': 'Full-time',
        'status': 'Applied',
        'applied_days_ago': 2,
        'deadline_in_days': 21,
        'notes': '',
        'job_description': '',
    },
]


# A fictional CV for the demo account. It matches some requirements of the sample jobs and
# misses others, so a comparison shows both.
SAMPLE_CV = """Nur Aisyah Binti Kamal (fictional sample)
Junior data and software developer

Education
Bachelor of Computer Science (Software Engineering), 2025

Experience
Data Intern, Riverbend Retail (fictional), Jan 2025 to Jun 2025
- Wrote SQL queries with joins and window functions to build weekly sales reports.
- Cleaned and merged sales data from three sources using Python and pandas.
- Built two Excel dashboards that the store managers used in weekly meetings.

Final year project: Clinic queue app
- Built a Django web app with a PostgreSQL database for a university clinic.
- Wrote unit tests for the booking logic and used Git for version control.

Skills
SQL, Python (pandas), Excel, Django, Git, HTML and CSS
Languages: English (fluent), Malay (native)
"""


def get_demo_user():
    """Return the demo user, creating it with no usable password (it is only entered by button)."""
    User = get_user_model()
    user, created = User.objects.get_or_create(username=settings.DEMO_USERNAME)
    if created:
        user.set_unusable_password()
        user.save(update_fields=['password'])
    return user


def reset_demo_account(collection):
    """Replace the demo user's applications with the sample set. Returns how many were added."""
    user = get_demo_user()
    owner_id = owner_key_for(user)
    today = django_timezone.localdate()

    documents = []
    for sample in SAMPLE_APPLICATIONS:
        applied = today - timedelta(days=sample['applied_days_ago'])
        deadline = (
            (today + timedelta(days=sample['deadline_in_days'])).isoformat()
            if sample['deadline_in_days'] is not None
            else None
        )
        history = [history_entry('Applied', _noon_utc(applied), 'created')]
        for status, days_after in sample['status_changes']:
            history.append(history_entry(status, _noon_utc(applied + timedelta(days=days_after)), 'changed'))
        updated = history[-1]['changed_at'] if len(history) > 1 else _noon_utc(applied)
        documents.append({
            'company': sample['company'],
            'role': sample['role'],
            'location': sample['location'],
            'job_type': sample['job_type'],
            'job_link': '',
            'notes': sample['notes'],
            'job_description': sample['job_description'],
            'ai_analysis': None,
            'date_applied': applied.isoformat(),
            'deadline_date': deadline,
            'status': sample['status'],
            'owner_id': owner_id,
            'status_history': history,
            'created_at': _noon_utc(applied),
            'updated_at': updated,
        })

    collection.delete_many({'owner_id': owner_id})
    collection.insert_many(documents)
    collection.database['profiles'].replace_one(
        {'owner_id': owner_id},
        {'owner_id': owner_id, 'cv_text': SAMPLE_CV, 'updated_at': _noon_utc(today)},
        upsert=True,
    )
    return len(documents)
