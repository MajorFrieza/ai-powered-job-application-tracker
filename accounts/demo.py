"""A shared demo account with fictional sample applications, for people trying the app.

Company names and job descriptions are invented. No AI analysis is stored: visitors can run
the real analysis themselves.
"""

from datetime import datetime, timedelta, timezone

from django.conf import settings
from django.contrib.auth import get_user_model
from django.utils import timezone as django_timezone

from .models import owner_key_for


SAMPLE_APPLICATIONS = [
    {
        'company': 'Brightwater Analytics',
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
        'role': 'Software Engineer Intern',
        'location': 'Remote',
        'job_type': 'Internship',
        'status': 'Applied',
        'applied_days_ago': 5,
        'deadline_in_days': 9,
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
    now = datetime.now(timezone.utc)

    documents = []
    for sample in SAMPLE_APPLICATIONS:
        applied = today - timedelta(days=sample['applied_days_ago'])
        deadline = (
            (today + timedelta(days=sample['deadline_in_days'])).isoformat()
            if sample['deadline_in_days'] is not None
            else None
        )
        updated = now - timedelta(days=min(sample['applied_days_ago'], 3))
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
            'created_at': updated,
            'updated_at': updated,
        })

    collection.delete_many({'owner_id': owner_id})
    collection.insert_many(documents)
    return len(documents)
