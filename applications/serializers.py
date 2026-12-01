from django.utils import timezone
from rest_framework import serializers

from .domains import InvalidDomain, normalize_domain


APPLICATION_STATUSES = ('Applied', 'Interview', 'Offer', 'Rejected')
JOB_TYPES = ('Full-time', 'Part-time', 'Contract', 'Temporary', 'Internship')


class ApplicationSerializer(serializers.Serializer):
    id = serializers.CharField(source='_id', read_only=True)
    company = serializers.CharField(max_length=120)
    role = serializers.CharField(max_length=120)
    location = serializers.CharField(required=False, allow_blank=True, max_length=120, default='')
    job_type = serializers.ChoiceField(choices=JOB_TYPES, required=False, allow_blank=True, default='')
    company_website = serializers.CharField(required=False, allow_blank=True, max_length=300, default='')
    job_link = serializers.URLField(required=False, allow_blank=True, default='')
    notes = serializers.CharField(required=False, allow_blank=True, default='')
    job_description = serializers.CharField(required=False, allow_blank=True, max_length=20000, default='')
    ai_analysis = serializers.JSONField(read_only=True, required=False, allow_null=True)
    date_applied = serializers.DateField(default=timezone.localdate)
    deadline_date = serializers.DateField(required=False, allow_null=True, default=None)
    status = serializers.ChoiceField(choices=APPLICATION_STATUSES, default='Applied')
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)

    def validate_company_website(self, value):
        try:
            return normalize_domain(value)
        except InvalidDomain:
            raise serializers.ValidationError('Enter a website like dhl.com.')


class ApplicationStatusSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=APPLICATION_STATUSES)


class JobDescriptionSerializer(serializers.Serializer):
    job_description = serializers.CharField(max_length=20000, allow_blank=False, trim_whitespace=True)


class AnalysisResultSerializer(serializers.Serializer):
    summary = serializers.CharField(max_length=1200)
    required_skills = serializers.ListField(
        child=serializers.CharField(max_length=100),
        max_length=20,
    )
    skills_to_highlight = serializers.ListField(
        child=serializers.CharField(max_length=100),
        max_length=20,
    )
    things_to_note = serializers.ListField(
        child=serializers.CharField(max_length=200),
        max_length=5,
        required=False,
        default=list,
    )


class AutofillRequestSerializer(serializers.Serializer):
    job_link = serializers.URLField(required=False, allow_blank=True, max_length=2000)
    job_text = serializers.CharField(required=False, allow_blank=True, max_length=20000, trim_whitespace=True)

    def validate(self, data):
        if bool(data.get('job_link')) == bool(data.get('job_text')):
            raise serializers.ValidationError('Provide either a job link or the job text.')
        return data
