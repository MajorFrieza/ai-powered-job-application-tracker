from django import forms
from django.utils import timezone

from .domains import InvalidDomain, normalize_domain
from .serializers import APPLICATION_STATUSES, JOB_TYPES


class ApplicationForm(forms.Form):
    company = forms.CharField(max_length=120)
    role = forms.CharField(max_length=120)
    location = forms.CharField(required=False, max_length=120)
    job_type = forms.ChoiceField(
        label='Job type',
        required=False,
        choices=[('', 'Not specified'), *[(value, value) for value in JOB_TYPES]],
    )
    company_website = forms.CharField(
        label='Company website',
        required=False,
        max_length=300,
        help_text='Used to show the company logo.',
        widget=forms.TextInput(attrs={'placeholder': 'e.g. dhl.com', 'inputmode': 'url', 'autocomplete': 'off'}),
    )
    job_link = forms.URLField(required=False)
    notes = forms.CharField(required=False, widget=forms.Textarea(attrs={'rows': 4}))
    job_description = forms.CharField(
        required=False,
        max_length=20000,
        widget=forms.Textarea(attrs={'rows': 8, 'placeholder': 'Paste the job description here'}),
    )
    date_applied = forms.DateField(
        initial=timezone.localdate,
        widget=forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'),
    )
    deadline_date = forms.DateField(
        label='Application deadline',
        required=False,
        widget=forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'),
    )
    status = forms.ChoiceField(choices=[(value, value) for value in APPLICATION_STATUSES])

    def clean_company_website(self):
        try:
            return normalize_domain(self.cleaned_data['company_website'])
        except InvalidDomain:
            raise forms.ValidationError('Enter a website like dhl.com.')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs['class'] = 'form-select' if isinstance(field.widget, forms.Select) else 'form-control'
