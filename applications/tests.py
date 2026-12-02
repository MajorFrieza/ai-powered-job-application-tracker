import csv
import io
import zipfile
import json
from datetime import date, datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from bson import ObjectId
from django.contrib.auth.models import User
from django.core.exceptions import ImproperlyConfigured
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import owner_key_for

from .ai_service import AnalysisProviderError, analyze_job_description, summary_word_limit
from . import autofill, logos
from .autofill import AutofillError


class AiServiceTests(TestCase):
    @override_settings(GEMINI_API_KEY='test-key', GEMINI_MODEL='test-model')
    @patch('applications.ai_service.genai.Client')
    def test_analysis_uses_one_structured_provider_call(self, gemini_client):
        gemini_client.return_value.models.generate_content.return_value = SimpleNamespace(
            text=(
                '{"summary":"Build APIs.","required_skills":["Python"],'
                '"skills_to_highlight":["Django"]}'
            )
        )

        result = analyze_job_description('Python backend engineer')

        self.assertEqual(result['summary'], 'Build APIs.')
        gemini_client.assert_called_once()
        self.assertEqual(gemini_client.call_args.kwargs['api_key'], 'test-key')
        http_options = gemini_client.call_args.kwargs['http_options']
        self.assertEqual(http_options.timeout, 15000)
        self.assertEqual(http_options.retry_options.attempts, 1)
        self.assertEqual(result['model'], 'test-model')
        gemini_client.return_value.models.generate_content.assert_called_once()
        call = gemini_client.return_value.models.generate_content.call_args.kwargs
        self.assertEqual(call['model'], 'test-model')
        self.assertEqual(call['config'].response_mime_type, 'application/json')
        self.assertIn('required_skills', call['config'].response_schema['properties'])
        self.assertIn('Python backend engineer', call['contents'])

    @override_settings(GEMINI_API_KEY='test-key', GEMINI_MODEL='test-model')
    @patch('applications.ai_service.genai.Client')
    def test_analysis_rejects_unexpected_provider_response(self, gemini_client):
        gemini_client.return_value.models.generate_content.return_value = SimpleNamespace(
            text='{"summary":"Incomplete"}'
        )

        with self.assertRaises(AnalysisProviderError):
            analyze_job_description('Python backend engineer')


class ApplicationApiTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='applicant', password='StrongPassword!42')
        self.client.force_login(self.user)

    @patch('applications.views.get_application_collection')
    def test_list_filters_by_logged_in_user(self, get_collection):
        get_collection.return_value.find.return_value = []

        response = self.client.get(reverse('application-list'))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), [])
        get_collection.return_value.find.assert_called_once_with({'owner_id': owner_key_for(self.user)})

    @patch('applications.views.get_application_collection')
    def test_create_saves_owner_and_returns_application(self, get_collection):
        application_id = ObjectId()
        get_collection.return_value.insert_one.return_value.inserted_id = application_id

        response = self.client.post(
            reverse('application-list'),
            {
                'company': 'Example Co',
                'role': 'Engineer',
                'date_applied': '2026-10-16',
                'deadline_date': '2026-10-31',
            },
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()['id'], str(application_id))
        saved_document = get_collection.return_value.insert_one.call_args.args[0]
        self.assertEqual(saved_document['owner_id'], owner_key_for(self.user))
        self.assertEqual(saved_document['date_applied'], '2026-10-16')
        self.assertEqual(saved_document['deadline_date'], '2026-10-31')

    @patch('applications.views.get_application_collection')
    def test_invalid_application_is_rejected(self, get_collection):
        response = self.client.post(
            reverse('application-list'),
            {
                'company': '',
                'role': 'Engineer',
                'date_applied': 'not-a-date',
                'deadline_date': 'not-a-date',
            },
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 400)
        get_collection.assert_not_called()

    @patch('applications.views.get_application_collection')
    def test_create_api_accepts_application_without_deadline(self, get_collection):
        get_collection.return_value.insert_one.return_value.inserted_id = ObjectId()

        response = self.client.post(
            reverse('application-list'),
            {'company': 'Example Co', 'role': 'Engineer'},
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 201)
        saved_document = get_collection.return_value.insert_one.call_args.args[0]
        self.assertIsNone(saved_document['deadline_date'])

    @patch('applications.views.get_application_collection')
    def test_cannot_retrieve_another_users_application(self, get_collection):
        application_id = ObjectId()
        get_collection.return_value.find_one.return_value = None

        response = self.client.get(reverse('application-detail', args=[application_id]))

        self.assertEqual(response.status_code, 404)
        get_collection.return_value.find_one.assert_called_once_with(
            {'_id': application_id, 'owner_id': owner_key_for(self.user)}
        )

    @patch('applications.views.get_application_collection')
    def test_put_updates_owned_application(self, get_collection):
        application_id = ObjectId()
        document = {
            '_id': application_id,
            'owner_id': owner_key_for(self.user),
            'company': 'Old Co',
            'role': 'Engineer',
            'job_link': '',
            'notes': '',
            'date_applied': '2026-10-16',
            'status': 'Applied',
            'created_at': datetime.now(timezone.utc),
            'updated_at': datetime.now(timezone.utc),
        }
        get_collection.return_value.find_one.return_value = document

        response = self.client.put(
            reverse('application-detail', args=[application_id]),
            {'company': 'New Co', 'role': 'Senior Engineer', 'date_applied': date.today().isoformat()},
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['company'], 'New Co')
        get_collection.return_value.update_one.assert_called_once()

    @patch('applications.views.get_application_collection')
    def test_delete_removes_owned_application(self, get_collection):
        application_id = ObjectId()
        get_collection.return_value.find_one.return_value = {'_id': application_id}

        response = self.client.delete(reverse('application-detail', args=[application_id]))

        self.assertEqual(response.status_code, 204)
        get_collection.return_value.delete_one.assert_called_once_with(
            {'_id': application_id, 'owner_id': owner_key_for(self.user)}
        )

    def test_api_requires_login(self):
        self.client.logout()

        response = self.client.get(reverse('application-list'))

        self.assertEqual(response.status_code, 403)

    @patch('applications.views.get_application_collection')
    def test_status_update_changes_only_owned_application(self, get_collection):
        application_id = ObjectId()
        get_collection.return_value.find_one.return_value = {
            '_id': application_id,
            'owner_id': owner_key_for(self.user),
            'company': 'Acme',
            'role': 'Engineer',
            'job_link': '',
            'notes': '',
            'date_applied': '2026-10-16',
            'status': 'Applied',
            'created_at': datetime.now(timezone.utc),
            'updated_at': datetime.now(timezone.utc),
        }

        response = self.client.patch(
            reverse('application-status', args=[application_id]),
            {'status': 'Interview'},
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['status'], 'Interview')
        get_collection.return_value.update_one.assert_called_once()
        self.assertEqual(
            get_collection.return_value.update_one.call_args.args[0],
            {'_id': application_id, 'owner_id': owner_key_for(self.user)},
        )

    @patch('applications.views.analyze_job_description')
    @patch('applications.views.get_application_collection')
    def test_analyze_saves_description_and_result_to_owned_application(
        self,
        get_collection,
        analyze_job_description,
    ):
        application_id = ObjectId()
        get_collection.return_value.find_one.return_value = {
            '_id': application_id,
            'owner_id': owner_key_for(self.user),
            'job_description': '',
        }
        analyze_job_description.return_value = {
            'summary': 'Build web APIs.',
            'required_skills': ['Python', 'Django'],
            'skills_to_highlight': ['REST APIs'],
        }

        response = self.client.post(
            reverse('application-analyze', args=[application_id]),
            {'job_description': 'We need a Python engineer with Django experience.'},
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['ai_analysis']['summary'], 'Build web APIs.')
        analyze_job_description.assert_called_once_with(
            'We need a Python engineer with Django experience.'
        )
        get_collection.return_value.update_one.assert_called_once()
        update_filter, update_command = get_collection.return_value.update_one.call_args.args
        self.assertEqual(update_filter, {'_id': application_id, 'owner_id': owner_key_for(self.user)})
        self.assertEqual(
            update_command['$set']['job_description'],
            'We need a Python engineer with Django experience.',
        )

    @patch('applications.views.analyze_job_description')
    @patch('applications.views.get_application_collection')
    def test_analyze_rejects_blank_description_without_calling_provider(
        self,
        get_collection,
        analyze_job_description,
    ):
        response = self.client.post(
            reverse('application-analyze', args=[ObjectId()]),
            {'job_description': '   '},
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 400)
        get_collection.assert_not_called()
        analyze_job_description.assert_not_called()

    @patch('applications.views.analyze_job_description')
    @patch('applications.views.get_application_collection')
    def test_analyze_does_not_call_provider_for_another_users_application(
        self,
        get_collection,
        analyze_job_description,
    ):
        get_collection.return_value.find_one.return_value = None

        response = self.client.post(
            reverse('application-analyze', args=[ObjectId()]),
            {'job_description': 'A valid job description.'},
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 404)
        analyze_job_description.assert_not_called()

    @patch('applications.views.get_application_collection')
    @override_settings(GEMINI_API_KEY=None)
    def test_analyze_reports_missing_api_key(self, get_collection):
        application_id = ObjectId()
        get_collection.return_value.find_one.return_value = {'_id': application_id}

        response = self.client.post(
            reverse('application-analyze', args=[application_id]),
            {'job_description': 'A valid job description.'},
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 503)
        self.assertContains(response, 'GEMINI_API_KEY', status_code=503)


class ApplicationPageTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='pageuser', password='StrongPassword!42')
        self.client.force_login(self.user)

    @patch('applications.views.get_application_collection')
    def test_list_page_shows_only_current_users_applications(self, get_collection):
        application_id = ObjectId()
        get_collection.return_value.find.return_value.sort.return_value = [
            {
                '_id': application_id,
                'company': 'Acme',
                'role': 'Engineer',
                'date_applied': '2026-10-16',
                'deadline_date': '2000-01-01',
                'status': 'Applied',
                'job_link': '',
                'notes': '',
            }
        ]

        response = self.client.get(reverse('application-list-page'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Acme')
        self.assertContains(response, 'class="is-deadline-passed"')
        self.assertContains(response, '2000-01-01')
        self.assertContains(response, f'/applications/{application_id}/edit/')
        get_collection.return_value.find.assert_called_once_with({'owner_id': owner_key_for(self.user)})

    @patch('applications.views.get_application_collection')
    def test_create_page_validates_and_saves_owned_application(self, get_collection):
        response = self.client.post(
            reverse('application-create-page'),
            {
                'company': 'Acme',
                'role': 'Engineer',
                'date_applied': '2026-10-16',
                'deadline_date': '2026-10-31',
                'status': 'Applied',
            },
        )

        self.assertRedirects(response, reverse('application-list-page'))
        saved_document = get_collection.return_value.insert_one.call_args.args[0]
        self.assertEqual(saved_document['owner_id'], owner_key_for(self.user))
        self.assertEqual(saved_document['date_applied'], '2026-10-16')

    @patch('applications.views.get_application_collection')
    def test_create_modal_returns_to_requested_application_view(self, get_collection):
        response = self.client.post(
            reverse('application-create-page'),
            {
                'company': 'Acme',
                'role': 'Engineer',
                'date_applied': '2026-10-16',
                'status': 'Interview',
                'return_to': 'board',
            },
        )

        self.assertRedirects(response, reverse('kanban-board'), fetch_redirect_response=False)
        get_collection.return_value.insert_one.assert_called_once()

    @patch('applications.views.get_application_collection')
    def test_create_page_renders_validation_errors(self, get_collection):
        response = self.client.post(
            reverse('application-create-page'),
            {
                'company': '',
                'role': '',
                'date_applied': 'bad-date',
                'deadline_date': 'bad-deadline',
                'status': 'Unknown',
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Enter a valid date')
        get_collection.assert_not_called()

    @patch('applications.views.get_application_collection')
    def test_edit_page_updates_only_owned_application(self, get_collection):
        application_id = ObjectId()
        get_collection.return_value.find_one.return_value = {
            '_id': application_id,
            'owner_id': owner_key_for(self.user),
            'company': 'Old Co',
            'role': 'Engineer',
            'date_applied': '2026-10-16',
            'status': 'Applied',
            'job_link': '',
            'notes': '',
        }

        response = self.client.post(
            reverse('application-edit-page', args=[application_id]),
            {
                'company': 'New Co',
                'role': 'Senior Engineer',
                'date_applied': '2026-10-17',
                'status': 'Interview',
            },
        )

        self.assertRedirects(response, reverse('application-list-page'))
        get_collection.return_value.update_one.assert_called_once()
        self.assertEqual(
            get_collection.return_value.update_one.call_args.args[0],
            {'_id': application_id, 'owner_id': owner_key_for(self.user)},
        )

    @patch('applications.views.get_application_collection')
    def test_delete_page_deletes_owned_application(self, get_collection):
        application_id = ObjectId()
        get_collection.return_value.find_one.return_value = {'_id': application_id}

        response = self.client.post(reverse('application-delete-page', args=[application_id]))

        self.assertRedirects(response, reverse('application-list-page'))
        get_collection.return_value.delete_one.assert_called_once_with(
            {'_id': application_id, 'owner_id': owner_key_for(self.user)}
        )

    def test_application_pages_require_login(self):
        self.client.logout()

        response = self.client.get(reverse('application-list-page'))

        self.assertRedirects(response, f'{reverse("login")}?next={reverse("application-list-page")}')

    @patch('applications.views.get_application_collection')
    def test_board_page_renders_status_columns(self, get_collection):
        get_collection.return_value.count_documents.return_value = 0

        response = self.client.get(reverse('kanban-board'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Applied')
        self.assertContains(response, 'Interview')
        self.assertContains(response, 'Offer')
        self.assertContains(response, 'Rejected')
        self.assertContains(response, 'applications/board.js')
        self.assertContains(response, '<h1>Applications</h1>')
        self.assertContains(response, 'add-application-modal')
        self.assertContains(response, 'id="id_deadline_date"')
        self.assertContains(response, 'data-status-filter')

    @patch('applications.views.get_application_collection')
    def test_list_page_shows_status_filter_and_add_dialog(self, get_collection):
        get_collection.return_value.find.return_value.sort.return_value = []
        get_collection.return_value.count_documents.return_value = 0

        response = self.client.get(reverse('application-list-page'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'No applications yet')
        self.assertContains(response, 'add-application-modal')
        self.assertContains(response, 'data-status-filter')

    @patch('applications.views.get_application_collection')
    def test_dashboard_counts_applications_by_status_for_current_user(self, get_collection):
        counts = {'Applied': 2, 'Interview': 1, 'Offer': 1, 'Rejected': 0}
        get_collection.return_value.count_documents.side_effect = (
            counts[application_status] for application_status in ('Applied', 'Interview', 'Offer', 'Rejected')
        )

        response = self.client.get(reverse('home'))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['status_counts'], counts)
        self.assertEqual(response.context['total_applications'], 4)
        self.assertContains(response, 'Last 6 weeks')
        self.assertContains(response, '<span class="stat-value" data-summary-count>2</span>')
        self.assertContains(response, 'applications/dashboard.js')
        self.assertEqual(get_collection.return_value.count_documents.call_count, 4)
        self.assertEqual(
            get_collection.return_value.count_documents.call_args_list[0].args[0],
            {'owner_id': owner_key_for(self.user), 'status': 'Applied'},
        )

    def test_anonymous_homepage_shows_landing_page_without_database(self):
        self.client.logout()

        response = self.client.get(reverse('home'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Your job search, finally organized.')
        self.assertNotIn('status_counts', response.context)

    @patch('applications.views.get_application_collection')
    def test_edit_page_shows_saved_analysis(self, get_collection):
        application_id = ObjectId()
        get_collection.return_value.find_one.return_value = {
            '_id': application_id,
            'owner_id': owner_key_for(self.user),
            'company': 'Acme',
            'role': 'Engineer',
            'date_applied': '2026-10-16',
            'status': 'Applied',
            'job_link': '',
            'notes': '',
            'job_description': 'A description',
            'ai_analysis': {
                'summary': 'Build APIs.',
                'required_skills': ['Python'],
                'skills_to_highlight': ['Django'],
            },
        }

        response = self.client.get(reverse('application-edit-page', args=[application_id]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Build APIs.')
        self.assertContains(response, 'Analyze with AI')


class SummaryLengthTests(TestCase):
    def test_word_limit_scales_with_description_length(self):
        self.assertEqual(summary_word_limit(' '.join(['word'] * 200)), 50)
        self.assertEqual(summary_word_limit(' '.join(['word'] * 2000)), 80)
        self.assertEqual(summary_word_limit(' '.join(['word'] * 30)), 15)

    @override_settings(GEMINI_API_KEY='test-key', GEMINI_MODEL='test-model')
    @patch('applications.ai_service.genai.Client')
    def test_prompt_states_limit_and_long_summary_is_cut_to_it(self, gemini_client):
        description = ' '.join(['word'] * 120)
        long_summary = 'First sentence is short. ' + ' '.join(['filler'] * 100) + '.'
        gemini_client.return_value.models.generate_content.return_value = SimpleNamespace(
            text=json.dumps({
                'summary': long_summary,
                'required_skills': ['Python'],
                'skills_to_highlight': ['Django'],
                'things_to_note': ['Salary not stated'],
            })
        )

        result = analyze_job_description(description)

        limit = summary_word_limit(description)
        config = gemini_client.return_value.models.generate_content.call_args.kwargs['config']
        self.assertIn(f'at most {limit} words', config.system_instruction)
        self.assertEqual(result['summary'], 'First sentence is short.')
        self.assertLess(len(result['summary'].split()), len(description.split()))
        self.assertEqual(result['things_to_note'], ['Salary not stated'])

    @override_settings(GEMINI_API_KEY='test-key', GEMINI_MODEL='test-model')
    @patch('applications.ai_service.genai.Client')
    def test_missing_things_to_note_defaults_to_empty_list(self, gemini_client):
        gemini_client.return_value.models.generate_content.return_value = SimpleNamespace(
            text=json.dumps({'summary': 'Build APIs.', 'required_skills': [], 'skills_to_highlight': []})
        )

        result = analyze_job_description('Python backend engineer building APIs for a payments team')

        self.assertEqual(result['things_to_note'], [])


class AnalysisAttributionPageTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='applicant', password='StrongPassword!42')
        self.client.force_login(self.user)

    @override_settings(GEMINI_MODEL='test-model')
    @patch('applications.views.analyze_job_description')
    @patch('applications.views.get_application_collection')
    def test_saved_analysis_records_model_and_time(self, get_collection, analyze):
        application_id = ObjectId()
        get_collection.return_value.find_one.return_value = {
            '_id': application_id, 'owner_id': owner_key_for(self.user), 'job_description': '',
        }
        analyze.return_value = {
            'summary': 'Backend role.',
            'required_skills': ['Python'],
            'skills_to_highlight': ['APIs'],
            'things_to_note': ['Salary not stated'],
        }

        response = self.client.post(
            reverse('application-analyze', args=[application_id]),
            {'job_description': 'Python backend role.'},
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 200)
        saved = get_collection.return_value.update_one.call_args.args[1]['$set']['ai_analysis']
        self.assertEqual(saved['model'], 'test-model')
        self.assertIsInstance(saved['analyzed_at'], datetime)
        self.assertEqual(response.json()['ai_analysis']['model'], 'test-model')

    @patch('applications.views.get_application_collection')
    def test_edit_page_attributes_saved_analysis(self, get_collection):
        application_id = ObjectId()
        get_collection.return_value.find_one.return_value = {
            '_id': application_id,
            'owner_id': owner_key_for(self.user),
            'company': 'Acme',
            'role': 'Engineer',
            'date_applied': '2026-10-16',
            'status': 'Applied',
            'job_description': 'A description',
            'ai_analysis': {
                'summary': 'Build APIs.',
                'required_skills': ['Python'],
                'skills_to_highlight': ['Django'],
                'things_to_note': ['On-call rotation'],
                'model': 'test-model',
                'analyzed_at': datetime(2026, 11, 30, 8, 0, tzinfo=timezone.utc),
            },
        }

        response = self.client.get(reverse('application-edit-page', args=[application_id]))

        self.assertContains(response, 'Things to note')
        self.assertContains(response, 'On-call rotation')
        self.assertContains(response, 'AI-generated by test-model on 30 Nov 2026')


def _addrinfo(*addresses):
    return [(None, None, None, '', (address, 443)) for address in addresses]


class FakeResponse:
    def __init__(self, status=200, headers=None, body=b''):
        self.status = status
        self.headers = headers or {}
        self._body = body

    def read(self, amount):
        chunk, self._body = self._body[:amount], self._body[amount:]
        return chunk

    def release_conn(self):
        pass


class AutofillUrlSafetyTests(TestCase):
    def assert_rejected(self, url):
        with self.assertRaises(AutofillError) as raised:
            autofill.fetch_page(url)
        self.assertEqual(raised.exception.status_code, 400)

    def test_rejects_non_web_schemes_ports_and_credentials(self):
        self.assert_rejected('file:///etc/passwd')
        self.assert_rejected('ftp://example.com/job')
        self.assert_rejected('https://example.com:8443/job')
        self.assert_rejected('https://user:secret@example.com/job')

    def test_rejects_hosts_that_resolve_to_private_addresses(self):
        for address in ('127.0.0.1', '10.0.0.5', '192.168.1.10', '169.254.169.254', '::1'):
            with self.subTest(address=address), patch(
                'applications.autofill.socket.getaddrinfo', return_value=_addrinfo(address)
            ):
                self.assert_rejected('https://jobs.example.com/posting')

    def test_rejects_host_with_any_private_address(self):
        with patch(
            'applications.autofill.socket.getaddrinfo',
            return_value=_addrinfo('93.184.215.14', '10.0.0.1'),
        ):
            self.assert_rejected('https://jobs.example.com/posting')

    @patch('applications.autofill.urllib3.HTTPSConnectionPool')
    @patch('applications.autofill.socket.getaddrinfo', return_value=_addrinfo('93.184.215.14'))
    def test_connects_to_the_checked_address_with_original_host(self, _getaddrinfo, pool_class):
        pool_class.return_value.urlopen.return_value = FakeResponse(
            headers={'Content-Type': 'text/html; charset=utf-8'}, body=b'<p>Hello</p>',
        )

        page = autofill.fetch_page('https://jobs.example.com/posting?id=7')

        self.assertEqual(page, '<p>Hello</p>')
        self.assertEqual(pool_class.call_args.args[0], '93.184.215.14')
        self.assertEqual(pool_class.call_args.kwargs['server_hostname'], 'jobs.example.com')
        self.assertEqual(pool_class.call_args.kwargs['assert_hostname'], 'jobs.example.com')
        method, path = pool_class.return_value.urlopen.call_args.args
        self.assertEqual(path, '/posting?id=7')
        self.assertEqual(pool_class.return_value.urlopen.call_args.kwargs['headers']['Host'], 'jobs.example.com')
        self.assertFalse(pool_class.return_value.urlopen.call_args.kwargs['redirect'])

    @patch('applications.autofill.urllib3.HTTPConnectionPool')
    @patch('applications.autofill.urllib3.HTTPSConnectionPool')
    def test_redirect_to_private_address_is_rejected(self, https_pool, http_pool):
        https_pool.return_value.urlopen.return_value = FakeResponse(
            status=302, headers={'Location': 'http://internal.example/admin'},
        )

        def resolve(host, *args, **kwargs):
            return _addrinfo('10.1.2.3' if host == 'internal.example' else '93.184.215.14')

        with patch('applications.autofill.socket.getaddrinfo', side_effect=resolve):
            self.assert_rejected('https://jobs.example.com/posting')
        http_pool.assert_not_called()

    @patch('applications.autofill.urllib3.HTTPSConnectionPool')
    @patch('applications.autofill.socket.getaddrinfo', return_value=_addrinfo('93.184.215.14'))
    def test_blocked_site_suggests_pasting_text(self, _getaddrinfo, pool_class):
        pool_class.return_value.urlopen.return_value = FakeResponse(status=999)

        with self.assertRaises(AutofillError) as raised:
            autofill.fetch_page('https://www.linkedin.com/jobs/view/1')

        self.assertTrue(raised.exception.suggest_paste)
        self.assertIn('does not allow automatic reading', str(raised.exception))

    @patch('applications.autofill.urllib3.HTTPSConnectionPool')
    @patch('applications.autofill.socket.getaddrinfo', return_value=_addrinfo('93.184.215.14'))
    def test_non_html_response_is_rejected(self, _getaddrinfo, pool_class):
        pool_class.return_value.urlopen.return_value = FakeResponse(
            headers={'Content-Type': 'application/pdf'}, body=b'%PDF',
        )

        with self.assertRaises(AutofillError):
            autofill.fetch_page('https://jobs.example.com/posting.pdf')

    @patch('applications.autofill.urllib3.HTTPSConnectionPool')
    @patch('applications.autofill.socket.getaddrinfo', return_value=_addrinfo('93.184.215.14'))
    def test_response_size_is_limited(self, _getaddrinfo, pool_class):
        pool_class.return_value.urlopen.return_value = FakeResponse(
            headers={'Content-Type': 'text/html'}, body=b'a' * (autofill.MAX_RESPONSE_BYTES + 5000),
        )

        page = autofill.fetch_page('https://jobs.example.com/posting')

        self.assertEqual(len(page), autofill.MAX_RESPONSE_BYTES)


JOB_POSTING_PAGE = r'''
<html><head><title>Backend Engineer</title>
<script type="application/ld+json">{ not valid json </script>
<script type="application/ld+json">
{"@context": "https://schema.org", "@graph": [
  {"@type": "Organization", "name": "Ignored"},
  {"@type": "JobPosting",
   "title": "Backend Engineer &amp; API Lead",
   "hiringOrganization": {"@type": "Organization", "name": "Acme Sdn Bhd", "sameAs": ["https://www.linkedin.com/company/acme", "https://www.acme.example/about"]},
   "jobLocation": {"@type": "Place", "address": {"addressLocality": "Kuching",
       "addressRegion": "Sarawak", "addressCountry": {"name": "Malaysia"}}},
   "employmentType": ["FULL_TIME"],
   "validThrough": "2026-12-31T23:59:59+08:00",
   "description": "<p>Build APIs.</p><ul><li>Python</li><li>Django</li></ul><script>alert(1)<\/script>"}
]}
</script></head><body><nav>Jobs Home</nav><p>Visible page text.</p></body></html>
'''


class StructuredDataTests(TestCase):
    def test_reads_job_posting_from_graph(self):
        _, blocks = autofill.read_page(JOB_POSTING_PAGE)

        fields = autofill.fields_from_structured_data(blocks)

        self.assertEqual(fields['company'], 'Acme Sdn Bhd')
        self.assertEqual(fields['company_website'], 'acme.example')  # The LinkedIn page is skipped.
        self.assertEqual(fields['role'], 'Backend Engineer & API Lead')
        self.assertEqual(fields['location'], 'Kuching, Sarawak, Malaysia')
        self.assertEqual(fields['job_type'], 'Full-time')
        self.assertEqual(fields['deadline_date'], '2026-12-31')
        self.assertEqual(fields['job_description'], 'Build APIs.\n- Python\n- Django')

    def test_remote_posting_is_labelled_remote(self):
        block = json.dumps({
            '@type': 'JobPosting', 'title': 'Designer', 'hiringOrganization': 'Globex',
            'jobLocationType': 'TELECOMMUTE',
        })

        fields = autofill.fields_from_structured_data([block])

        self.assertEqual(fields['location'], 'Remote')

    def test_posting_without_title_is_ignored(self):
        block = json.dumps({'@type': 'JobPosting', 'hiringOrganization': 'Globex'})

        self.assertIsNone(autofill.fields_from_structured_data([block]))

    def test_page_text_skips_scripts_and_styles(self):
        text, _ = autofill.read_page('<style>.x{}</style><p>Hello <b>there</b></p><script>var a;</script>')

        self.assertEqual(text, 'Hello there')


SOURCE_TEXT = (
    'Careers home | Sign in\n'
    'Junior Data Analyst\n'
    'Globex Corporation\n'
    'Kuala Lumpur, Malaysia · Full time\n'
    'About the role\n'
    'You will build dashboards and clean data for the sales team.\n'
    'Requirements: SQL, Excel, and clear communication.\n'
    'Applications close on 15 January 2027.\n'
    'Similar jobs\n'
    'Senior Data Analyst at Initech'
)


class VerifiedAiFieldsTests(TestCase):
    today = date(2026, 11, 30)

    def extracted(self, **overrides):
        values = {
            'company': 'Globex Corporation',
            'role': 'Junior Data Analyst',
            'location': 'Kuala Lumpur, Malaysia',
            'job_type': 'Full-time',
            'deadline_text': 'Applications close on 15 January 2027',
            'deadline_date': '2027-01-15',
            'description_first_words': 'About the role You will build dashboards',
            'description_last_words': 'Applications close on 15 January 2027.',
        }
        values.update(overrides)
        return values

    def test_confirmed_values_are_kept_and_description_is_copied_verbatim(self):
        fields = autofill.verified_ai_fields(SOURCE_TEXT, self.extracted(), today=self.today)

        self.assertEqual(fields['company'], 'Globex Corporation')
        self.assertEqual(fields['role'], 'Junior Data Analyst')
        self.assertEqual(fields['location'], 'Kuala Lumpur, Malaysia')
        self.assertEqual(fields['job_type'], 'Full-time')
        self.assertEqual(fields['deadline_date'], '2027-01-15')
        self.assertTrue(fields['job_description'].startswith('About the role\nYou will build'))
        self.assertTrue(fields['job_description'].endswith('15 January 2027.'))
        self.assertNotIn('Similar jobs', fields['job_description'])
        self.assertIn(fields['job_description'], SOURCE_TEXT)

    def test_values_not_in_the_text_are_dropped(self):
        fields = autofill.verified_ai_fields(
            SOURCE_TEXT,
            self.extracted(company='Globex Inc', location='Singapore', job_type='Contract'),
            today=self.today,
        )

        self.assertNotIn('company', fields)
        self.assertNotIn('location', fields)
        self.assertNotIn('job_type', fields)

    def test_deadline_needs_its_words_in_the_text(self):
        fields = autofill.verified_ai_fields(
            SOURCE_TEXT,
            self.extracted(deadline_text='Closing date: 20 January 2027', deadline_date='2027-01-20'),
            today=self.today,
        )

        self.assertNotIn('deadline_date', fields)

    def test_description_is_dropped_when_its_words_are_not_found(self):
        fields = autofill.verified_ai_fields(
            SOURCE_TEXT,
            self.extracted(description_first_words='We are hiring a rockstar'),
            today=self.today,
        )

        self.assertNotIn('job_description', fields)

    def test_matching_ignores_case_spacing_and_typographic_quotes(self):
        text = 'Role: Customer   Success Lead at O’Brien & Sons'
        fields = autofill.verified_ai_fields(
            text, self.extracted(company="o'brien & sons", role='Customer Success Lead'), today=self.today,
        )

        self.assertEqual(fields['company'], "o'brien & sons")
        self.assertEqual(fields['role'], 'Customer Success Lead')


class AutofillEntryPointTests(TestCase):
    today = date(2026, 11, 30)

    @patch('applications.autofill.extract_job_fields')
    @patch('applications.autofill.fetch_page', return_value=JOB_POSTING_PAGE)
    def test_structured_data_is_used_without_calling_ai(self, _fetch, extract):
        result = autofill.autofill_from_url('https://jobs.example.com/1', today=self.today)

        extract.assert_not_called()
        self.assertEqual(result['source'], 'structured_data')
        self.assertEqual(result['fields']['company'], 'Acme Sdn Bhd')
        self.assertEqual(result['fields']['job_link'], 'https://jobs.example.com/1')
        self.assertEqual(result['missing'], [])

    @patch('applications.autofill.extract_job_fields')
    @patch('applications.autofill.fetch_page')
    def test_page_without_structured_data_uses_verified_ai(self, fetch, extract):
        fetch.return_value = '<html><body>' + ''.join(
            f'<p>{line}</p>' for line in SOURCE_TEXT.split('\n')
        ) + '<p>' + 'More detail about the team. ' * 10 + '</p></body></html>'
        extract.return_value = {
            'company': 'Globex Corporation', 'role': 'Junior Data Analyst', 'location': 'Mars',
            'job_type': '', 'deadline_text': '', 'deadline_date': '',
            'description_first_words': '', 'description_last_words': '',
        }

        result = autofill.autofill_from_url('https://jobs.example.com/2', today=self.today)

        self.assertEqual(result['source'], 'page_text')
        self.assertEqual(result['fields']['role'], 'Junior Data Analyst')
        self.assertNotIn('location', result['fields'])
        self.assertIn('location', result['missing'])

    @patch('applications.autofill.extract_job_fields')
    @patch('applications.autofill.fetch_page', return_value='<html><body><p>Please sign in.</p></body></html>')
    def test_login_wall_suggests_pasting_text(self, _fetch, extract):
        with self.assertRaises(AutofillError) as raised:
            autofill.autofill_from_url('https://jobs.example.com/3', today=self.today)

        self.assertTrue(raised.exception.suggest_paste)
        extract.assert_not_called()

    @patch('applications.autofill.extract_job_fields')
    def test_pasted_text_is_kept_as_the_description(self, extract):
        extract.return_value = {
            'company': 'Globex Corporation', 'role': 'Junior Data Analyst', 'location': '',
            'job_type': 'Full-time', 'deadline_text': '', 'deadline_date': '',
            'description_first_words': '', 'description_last_words': '',
        }

        result = autofill.autofill_from_text(SOURCE_TEXT, today=self.today)

        self.assertEqual(result['source'], 'pasted_text')
        self.assertEqual(result['fields']['job_description'], SOURCE_TEXT)
        self.assertEqual(result['fields']['job_type'], 'Full-time')
        self.assertNotIn('job_link', result['fields'])


class AutofillViewTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='applicant', password='StrongPassword!42')
        self.client.force_login(self.user)

    def post(self, data):
        return self.client.post(reverse('application-autofill'), data, content_type='application/json')

    def test_requires_login(self):
        self.client.logout()

        response = self.post({'job_link': 'https://jobs.example.com/1'})

        self.assertEqual(response.status_code, 403)

    def test_requires_exactly_one_of_link_or_text(self):
        self.assertEqual(self.post({}).status_code, 400)
        self.assertEqual(
            self.post({'job_link': 'https://jobs.example.com/1', 'job_text': 'Some text'}).status_code, 400,
        )

    @patch('applications.views.get_application_collection')
    @patch('applications.views.autofill_from_url')
    def test_returns_fields_without_saving_anything(self, autofill_from_url, get_collection):
        autofill_from_url.return_value = {
            'fields': {'company': 'Acme'}, 'source': 'structured_data', 'missing': ['location'],
        }

        response = self.post({'job_link': 'https://jobs.example.com/1'})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['fields'], {'company': 'Acme'})
        get_collection.assert_not_called()

    @patch('applications.views.autofill_from_url')
    def test_reports_errors_with_paste_hint(self, autofill_from_url):
        autofill_from_url.side_effect = AutofillError('Blocked. Paste the job text instead.', suggest_paste=True)

        response = self.post({'job_link': 'https://www.linkedin.com/jobs/view/1'})

        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json(), {'detail': 'Blocked. Paste the job text instead.', 'suggest_paste': True})

    @patch('applications.views.autofill_from_text')
    def test_pasted_text_uses_text_extraction(self, autofill_from_text):
        autofill_from_text.return_value = {'fields': {}, 'source': 'pasted_text', 'missing': []}

        response = self.post({'job_text': 'A posting'})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(autofill_from_text.call_args.args[0], 'A posting')

    @patch('applications.views.get_application_collection')
    def test_add_dialog_offers_autofill_but_edit_page_does_not(self, get_collection):
        get_collection.return_value.find.return_value.sort.return_value = []
        get_collection.return_value.count_documents.return_value = 0
        list_page = self.client.get(reverse('application-list-page'))
        self.assertContains(list_page, 'data-autofill')
        self.assertContains(list_page, 'applications/autofill.js')

        application_id = ObjectId()
        get_collection.return_value.find_one.return_value = {
            '_id': application_id, 'owner_id': owner_key_for(self.user), 'company': 'Acme',
            'role': 'Engineer', 'date_applied': '2026-10-16', 'status': 'Applied',
        }
        edit_page = self.client.get(reverse('application-edit-page', args=[application_id]))
        self.assertNotContains(edit_page, 'data-autofill')
        self.assertContains(edit_page, 'id="id_location"')
        self.assertContains(edit_page, 'id="id_job_type"')


class AiProviderErrorTests(TestCase):
    @override_settings(GEMINI_API_KEY='test-key', GEMINI_MODEL='test-model')
    @patch('applications.ai_service.genai.Client')
    def test_overloaded_provider_reports_busy(self, gemini_client):
        from google.genai.errors import ServerError

        gemini_client.return_value.models.generate_content.side_effect = ServerError(
            503, {'error': {'code': 503, 'message': 'High demand', 'status': 'UNAVAILABLE'}},
        )

        with self.assertRaisesMessage(AnalysisProviderError, 'busy right now'):
            analyze_job_description('Python backend engineer')


GOOD_ANALYSIS_JSON = json.dumps({
    'summary': 'Backend role.', 'required_skills': ['Python'],
    'skills_to_highlight': ['APIs'], 'things_to_note': [],
})


def _gemini_error(code):
    from google.genai.errors import ClientError, ServerError

    error_class = ServerError if code >= 500 else ClientError
    return error_class(code, {'error': {'code': code, 'message': 'error', 'status': 'ERROR'}})


@override_settings(
    GEMINI_API_KEY='test-key', GEMINI_MODEL='main-model', GEMINI_FALLBACK_MODEL='lite-model',
    AI_TIMEOUT_SECONDS=15,
)
class AiProviderChainTests(TestCase):
    @patch('applications.ai_service.genai.Client')
    def test_busy_main_model_falls_back_to_lite_model(self, gemini_client):
        generate = gemini_client.return_value.models.generate_content
        generate.side_effect = [_gemini_error(503), SimpleNamespace(text=GOOD_ANALYSIS_JSON)]

        result = analyze_job_description('Python backend engineer building APIs for payments')

        self.assertEqual([call.kwargs['model'] for call in generate.call_args_list], ['main-model', 'lite-model'])
        self.assertEqual(result['model'], 'lite-model')

    @patch('applications.ai_service.genai.Client')
    def test_all_models_busy_reports_busy(self, gemini_client):
        gemini_client.return_value.models.generate_content.side_effect = [_gemini_error(503), _gemini_error(429)]

        with self.assertRaisesMessage(AnalysisProviderError, 'busy right now'):
            analyze_job_description('Python backend engineer')

    @override_settings(GEMINI_API_KEY='')
    def test_no_provider_configured_is_a_configuration_error(self):
        with self.assertRaises(ImproperlyConfigured):
            analyze_job_description('Python backend engineer')

    @override_settings(GEMINI_FALLBACK_MODEL='')
    @patch('applications.ai_service.genai.Client')
    def test_fallback_model_can_be_turned_off(self, gemini_client):
        gemini_client.return_value.models.generate_content.side_effect = [_gemini_error(503)]

        with self.assertRaises(AnalysisProviderError):
            analyze_job_description('Python backend engineer')

        self.assertEqual(gemini_client.return_value.models.generate_content.call_count, 1)


class DeadlinePassedTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='applicant', password='StrongPassword!42')
        self.client.force_login(self.user)

    def application(self, **fields):
        return {
            '_id': ObjectId(), 'owner_id': owner_key_for(self.user), 'company': 'Acme', 'role': 'Engineer',
            'date_applied': '2026-10-16', 'status': 'Applied', **fields,
        }

    @patch('applications.views.django_timezone.localdate', return_value=date(2026, 11, 30))
    @patch('applications.views.get_application_collection')
    def test_list_page_highlights_passed_deadlines_except_rejected(self, get_collection, _localdate):
        get_collection.return_value.find.return_value.sort.return_value = [
            self.application(company='Passed Co', deadline_date='2026-11-29'),
            self.application(company='Future Co', deadline_date='2026-12-05'),
            self.application(company='Rejected Co', deadline_date='2026-11-01', status='Rejected'),
        ]
        get_collection.return_value.count_documents.return_value = 0

        response = self.client.get(reverse('application-list-page'))

        applications = {item['company']: item for item in response.context['applications']}
        self.assertTrue(applications['Passed Co']['deadline_expired'])
        self.assertFalse(applications['Future Co']['deadline_expired'])
        self.assertFalse(applications['Rejected Co']['deadline_expired'])
        self.assertContains(response, 'class="is-deadline-passed"', count=1)
        self.assertContains(response, '<span class="deadline-label">Deadline passed</span>', count=1)  # Shown only for Passed Co.

    @patch('applications.views.django_timezone.localdate', return_value=date(2026, 11, 30))
    @patch('applications.views.get_application_collection')
    def test_deadline_today_has_not_passed(self, get_collection, _localdate):
        get_collection.return_value.find.return_value.sort.return_value = [
            self.application(deadline_date='2026-11-30'),
        ]
        get_collection.return_value.count_documents.return_value = 0

        response = self.client.get(reverse('application-list-page'))

        self.assertFalse(response.context['applications'][0]['deadline_expired'])
        self.assertNotContains(response, 'is-deadline-passed')

    @patch('applications.views.django_timezone.localdate', return_value=date(2026, 11, 30))
    @patch('applications.views.get_application_collection')
    def test_overview_highlights_recent_application_with_passed_deadline(self, get_collection, _localdate):
        get_collection.return_value.find.return_value.sort.return_value.limit.return_value = [
            self.application(deadline_date='2026-11-20'),
        ]
        get_collection.return_value.count_documents.return_value = 1

        response = self.client.get(reverse('home'))

        self.assertContains(response, 'app-row is-deadline-passed')
        self.assertContains(response, 'Deadline passed: 20 Nov')
        self.assertNotContains(response, 'Needs attention')

    def test_application_form_has_no_next_step_fields(self):
        from .forms import ApplicationForm

        self.assertNotIn('next_step', ApplicationForm().fields)
        self.assertNotIn('next_step_date', ApplicationForm().fields)


PNG_BYTES = b'\x89PNG\r\n\x1a\nfake-image'


class CompanyWebsiteFieldTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='applicant', password='StrongPassword!42')
        self.client.force_login(self.user)

    @patch('applications.views.get_application_collection')
    def test_form_saves_website_as_bare_domain(self, get_collection):
        self.client.post(reverse('application-create-page'), {
            'company': 'DHL', 'role': 'Engineer', 'date_applied': '2026-11-30', 'status': 'Applied',
            'company_website': 'https://www.DHL.com/my-en/home.html',
        })

        saved = get_collection.return_value.insert_one.call_args.args[0]
        self.assertEqual(saved['company_website'], 'dhl.com')

    @patch('applications.views.get_application_collection')
    def test_invalid_website_is_rejected(self, get_collection):
        for value in ('dhl', '192.168.1.1', 'localhost', 'bad_domain.com'):
            with self.subTest(value=value):
                response = self.client.post(
                    reverse('application-list'),
                    {'company': 'DHL', 'role': 'Engineer', 'company_website': value},
                    content_type='application/json',
                )
                self.assertEqual(response.status_code, 400)
                self.assertIn('company_website', response.json())

    @patch('applications.views.get_application_collection')
    def test_list_shows_logo_only_when_website_is_saved(self, get_collection):
        get_collection.return_value.find.return_value.sort.return_value = [
            {'_id': ObjectId(), 'owner_id': owner_key_for(self.user), 'company': 'DHL', 'role': 'Engineer',
             'date_applied': '2026-11-30', 'status': 'Applied', 'company_website': 'dhl.com'},
            {'_id': ObjectId(), 'owner_id': owner_key_for(self.user), 'company': 'Digital Omnis', 'role': 'Engineer',
             'date_applied': '2026-11-30', 'status': 'Applied'},
        ]
        get_collection.return_value.count_documents.return_value = 0

        response = self.client.get(reverse('application-list-page'))

        self.assertContains(response, 'src="/logos/dhl.com/"', count=1)
        self.assertContains(response, 'class="company-logo"', count=1)


@override_settings(CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}})
class CompanyLogoViewTests(TestCase):
    def setUp(self):
        from django.core.cache import cache

        cache.clear()
        self.user = User.objects.create_user(username='applicant', password='StrongPassword!42')
        self.client.force_login(self.user)

    @patch('applications.views.find_logo', return_value=('image/png', PNG_BYTES))
    @patch('applications.views.get_application_collection')
    def test_serves_logo_for_a_saved_website(self, get_collection, find_logo):
        get_collection.return_value.count_documents.return_value = 1

        response = self.client.get(reverse('company-logo', args=['dhl.com']))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'image/png')
        self.assertEqual(response.content, PNG_BYTES)
        self.assertIn('max-age', response['Cache-Control'])
        self.assertEqual(response['X-Content-Type-Options'], 'nosniff')
        get_collection.return_value.count_documents.assert_called_once_with(
            {'owner_id': owner_key_for(self.user), 'company_website': 'dhl.com'}, limit=1,
        )

    @patch('applications.views.find_logo')
    @patch('applications.views.get_application_collection')
    def test_refuses_websites_not_saved_by_the_user(self, get_collection, find_logo):
        get_collection.return_value.count_documents.return_value = 0

        response = self.client.get(reverse('company-logo', args=['internal.example']))

        self.assertEqual(response.status_code, 404)
        find_logo.assert_not_called()

    @patch('applications.views.find_logo', return_value=None)
    @patch('applications.views.get_application_collection')
    def test_missing_logo_returns_404_so_the_letter_stays(self, get_collection, _find_logo):
        get_collection.return_value.count_documents.return_value = 1

        response = self.client.get(reverse('company-logo', args=['dhl.com']))

        self.assertEqual(response.status_code, 404)

    def test_requires_login(self):
        self.client.logout()

        response = self.client.get(reverse('company-logo', args=['dhl.com']))

        self.assertEqual(response.status_code, 302)


@override_settings(CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}})
class FindLogoTests(TestCase):
    def setUp(self):
        from django.core.cache import cache

        cache.clear()

    @patch('applications.logos.fetch_image')
    @patch('applications.logos.fetch_page_and_url')
    def test_prefers_the_largest_icon_the_site_declares(self, fetch_page, fetch_image):
        fetch_page.return_value = ('https://www.dhl.com/my-en/home.html', '''
            <link rel="icon" href="/favicon-16.png" sizes="16x16">
            <link rel="icon" type="image/svg+xml" href="/logo.svg">
            <link rel="apple-touch-icon" href="/touch.png">
        ''')
        fetch_image.return_value = ('image/png', PNG_BYTES)

        self.assertEqual(logos.find_logo('dhl.com'), ('image/png', PNG_BYTES))
        fetch_image.assert_called_once_with('https://www.dhl.com/touch.png', timeouts=logos.LOGO_TIMEOUTS)

    @patch('applications.logos.fetch_image')
    @patch('applications.logos.fetch_page_and_url')
    def test_falls_back_to_icon_services_then_caches(self, fetch_page, fetch_image):
        fetch_page.side_effect = AutofillError('blocked')
        fetch_image.side_effect = [AutofillError('no touch icon'), ('image/x-icon', b'icon')]

        self.assertEqual(logos.find_logo('dhl.com'), ('image/x-icon', b'icon'))
        self.assertIn('icons.duckduckgo.com', fetch_image.call_args.args[0])

        fetch_image.reset_mock()
        self.assertEqual(logos.find_logo('dhl.com'), ('image/x-icon', b'icon'))
        fetch_image.assert_not_called()

    @patch('applications.logos.fetch_image', side_effect=AutofillError('none'))
    @patch('applications.logos.fetch_page_and_url', side_effect=AutofillError('blocked'))
    def test_remembers_when_no_logo_exists(self, _fetch_page, fetch_image):
        self.assertIsNone(logos.find_logo('no-logo.example'))
        calls = fetch_image.call_count

        self.assertIsNone(logos.find_logo('no-logo.example'))
        self.assertEqual(fetch_image.call_count, calls)

    @patch('applications.autofill.urllib3.HTTPSConnectionPool')
    @patch('applications.autofill.socket.getaddrinfo', return_value=_addrinfo('93.184.215.14'))
    def test_svg_and_placeholder_responses_are_not_used(self, _getaddrinfo, pool_class):
        for response in (
            FakeResponse(headers={'Content-Type': 'image/svg+xml'}, body=b'<svg onload="alert(1)"/>'),
            FakeResponse(status=404, headers={'Content-Type': 'image/png'}, body=PNG_BYTES),
        ):
            with self.subTest(status=response.status):
                pool_class.return_value.urlopen.return_value = response
                with self.assertRaises(AutofillError):
                    autofill.fetch_image('https://icons.example.com/logo')


class AutofillCompanyWebsiteTests(TestCase):
    def test_ai_website_must_appear_in_text_and_not_be_a_job_site(self):
        text = 'DHL Express is hiring. Learn more at www.dhl.com. Apply on jobstreet.com.'
        base = {'company': 'DHL Express', 'role': '', 'location': '', 'job_type': 'Not stated',
                'deadline_text': '', 'deadline_date': '', 'description_first_words': '',
                'description_last_words': ''}

        self.assertEqual(
            autofill.verified_ai_fields(text, {**base, 'company_website': 'https://www.dhl.com'})['company_website'],
            'dhl.com',
        )
        self.assertNotIn('company_website', autofill.verified_ai_fields(text, {**base, 'company_website': 'dhl.de'}))
        self.assertNotIn('company_website', autofill.verified_ai_fields(text, {**base, 'company_website': 'jobstreet.com'}))


class SortFilterAndTimeZoneTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='applicant', password='StrongPassword!42')
        self.client.force_login(self.user)

    def test_app_uses_malaysia_time_by_default(self):
        from django.conf import settings

        self.assertEqual(settings.TIME_ZONE, 'Asia/Kuala_Lumpur')

    @patch('applications.context_processors.timezone.localdate', return_value=date(2026, 12, 1))
    @patch('applications.views.get_application_collection')
    def test_pages_tell_the_browser_todays_date(self, get_collection, _localdate):
        get_collection.return_value.count_documents.return_value = 0

        response = self.client.get(reverse('kanban-board'))

        self.assertContains(response, 'data-today="2026-12-01"')

    @patch('applications.views.get_application_collection')
    def test_board_and_list_offer_deadline_filters_and_sorting(self, get_collection):
        get_collection.return_value.count_documents.return_value = 0
        get_collection.return_value.find.return_value.sort.return_value = []

        for name in ('kanban-board', 'application-list-page'):
            with self.subTest(page=name):
                response = self.client.get(reverse(name))
                self.assertContains(response, '<option value="deadline-passed">Deadline passed</option>')
                self.assertContains(response, '<option value="deadline-soon">Deadline within 7 days</option>')
                self.assertContains(response, '<option value="deadline-asc">Deadline, soonest first</option>')
                self.assertContains(response, 'applications/application-filters.js')

    @patch('applications.views.get_application_collection')
    def test_list_rows_carry_dates_for_sorting(self, get_collection):
        get_collection.return_value.count_documents.return_value = 0
        get_collection.return_value.find.return_value.sort.return_value = [{
            '_id': ObjectId(), 'owner_id': owner_key_for(self.user), 'company': 'Acme', 'role': 'Engineer',
            'date_applied': '2026-11-20', 'deadline_date': '2026-12-05', 'status': 'Applied',
        }, {
            '_id': ObjectId(), 'owner_id': owner_key_for(self.user), 'company': 'Globex', 'role': 'Analyst',
            'date_applied': '2026-11-21', 'deadline_date': None, 'status': 'Applied',
        }]

        response = self.client.get(reverse('application-list-page'))

        self.assertContains(response, 'data-applied="2026-11-20"')
        self.assertContains(response, 'data-deadline="2026-12-05"')
        self.assertContains(response, 'data-deadline=""')


class CsvExportTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='applicant', password='StrongPassword!42')
        self.client.force_login(self.user)

    @patch('applications.views.get_application_collection')
    def test_exports_only_the_users_applications_as_csv(self, get_collection):
        get_collection.return_value.find.return_value.sort.return_value = [{
            'company': 'Acme, Inc.', 'role': 'Engineer', 'status': 'Interview', 'date_applied': '2026-11-20',
            'deadline_date': None, 'location': 'Kuching', 'notes': 'Line one\nLine two — café',
        }]

        response = self.client.get(reverse('application-export-csv'))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'text/csv; charset=utf-8')
        self.assertIn('attachment; filename="applications-', response['Content-Disposition'])
        get_collection.return_value.find.assert_called_once_with({'owner_id': owner_key_for(self.user)})
        text = response.content.decode('utf-8')
        self.assertTrue(text.startswith('﻿Company,Role,Status,Date applied,Deadline'))
        rows = list(csv.reader(io.StringIO(text.lstrip('﻿'))))
        self.assertEqual(rows[1][:4], ['Acme, Inc.', 'Engineer', 'Interview', '2026-11-20'])
        self.assertEqual(rows[1][-1], 'Line one\nLine two — café')

    def test_formula_cells_are_neutralised(self):
        from .export import applications_csv

        text = applications_csv([{'company': '=HYPERLINK("http://evil.example")', 'role': '+1', 'notes': '-2', 'location': '@x'}])
        row = list(csv.reader(io.StringIO(text.lstrip('﻿'))))[1]

        self.assertEqual(row[0], '\'=HYPERLINK("http://evil.example")')
        self.assertEqual(row[1], "'+1")
        self.assertEqual(row[5], "'@x")
        self.assertEqual(row[-1], "'-2")

    def test_export_requires_login(self):
        self.client.logout()
        self.assertEqual(self.client.get(reverse('application-export-csv')).status_code, 302)


class EmptyStateTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='applicant', password='StrongPassword!42')
        self.client.force_login(self.user)

    @patch('applications.views.get_application_collection')
    def test_new_user_sees_welcome_instead_of_empty_charts(self, get_collection):
        get_collection.return_value.count_documents.return_value = 0

        response = self.client.get(reverse('home'))

        self.assertContains(response, 'No applications yet')
        self.assertNotContains(response, 'Last 6 weeks')
        self.assertNotContains(response, 'response rate')

    @patch('applications.views.get_application_collection')
    def test_board_shows_loading_state_and_empty_message(self, get_collection):
        get_collection.return_value.count_documents.return_value = 0

        response = self.client.get(reverse('kanban-board'))

        self.assertContains(response, 'class="board-loading', count=4)
        self.assertContains(response, 'No applications yet')


class StatusHistoryTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='applicant', password='StrongPassword!42')
        self.client.force_login(self.user)

    @patch('applications.views.get_application_collection')
    def test_new_application_starts_its_history(self, get_collection):
        get_collection.return_value.insert_one.return_value.inserted_id = ObjectId()

        self.client.post(reverse('application-list'), {'company': 'Acme', 'role': 'Engineer', 'status': 'Interview'},
                         content_type='application/json')

        history = get_collection.return_value.insert_one.call_args.args[0]['status_history']
        self.assertEqual([(entry['status'], entry['source']) for entry in history], [('Interview', 'created')])

    @patch('applications.views.get_application_collection')
    def test_status_change_is_recorded(self, get_collection):
        application_id = ObjectId()
        get_collection.return_value.find_one.return_value = {
            '_id': application_id, 'owner_id': owner_key_for(self.user), 'company': 'Acme', 'role': 'Engineer',
            'date_applied': '2026-11-01', 'status': 'Applied',
        }

        self.client.patch(reverse('application-status', args=[application_id]), {'status': 'Interview'},
                          content_type='application/json')

        command = get_collection.return_value.update_one.call_args.args[1]
        self.assertEqual(command['$set']['status'], 'Interview')
        self.assertEqual(command['$push']['status_history']['status'], 'Interview')
        self.assertEqual(command['$push']['status_history']['source'], 'changed')

    @patch('applications.views.get_application_collection')
    def test_unchanged_status_adds_no_history(self, get_collection):
        application_id = ObjectId()
        get_collection.return_value.find_one.return_value = {
            '_id': application_id, 'owner_id': owner_key_for(self.user), 'company': 'Acme', 'role': 'Engineer',
            'date_applied': '2026-11-01', 'status': 'Applied',
        }

        self.client.patch(reverse('application-status', args=[application_id]), {'status': 'Applied'},
                          content_type='application/json')

        self.assertNotIn('$push', get_collection.return_value.update_one.call_args.args[1])

    @patch('applications.views.get_application_collection')
    def test_edit_page_status_change_is_recorded(self, get_collection):
        application_id = ObjectId()
        get_collection.return_value.find_one.return_value = {
            '_id': application_id, 'owner_id': owner_key_for(self.user), 'company': 'Acme', 'role': 'Engineer',
            'date_applied': '2026-11-01', 'status': 'Interview', 'job_description': '',
        }

        self.client.post(reverse('application-edit-page', args=[application_id]), {
            'company': 'Acme', 'role': 'Engineer', 'date_applied': '2026-11-01', 'status': 'Offer',
        })

        command = get_collection.return_value.update_one.call_args.args[1]
        self.assertEqual(command['$push']['status_history']['status'], 'Offer')

    def test_timeline_starts_with_the_date_applied(self):
        from .history import timeline

        steps = timeline({
            'date_applied': '2026-11-01', 'status': 'Offer',
            'status_history': [
                {'status': 'Applied', 'changed_at': datetime(2026, 11, 3, tzinfo=timezone.utc), 'source': 'created'},
                {'status': 'Interview', 'changed_at': datetime(2026, 11, 10, 2, 0, tzinfo=timezone.utc), 'source': 'changed'},
                {'status': 'Offer', 'changed_at': datetime(2026, 11, 20, 20, 0, tzinfo=timezone.utc), 'source': 'changed'},
            ],
        })

        self.assertEqual([(step['status'], step['date']) for step in steps], [
            ('Applied', date(2026, 11, 1)),
            ('Interview', date(2026, 11, 10)),
            ('Offer', date(2026, 11, 21)),  # 20:00 UTC is the next morning in Malaysia.
        ])

    def test_timeline_of_older_application_does_not_invent_dates(self):
        from .history import timeline

        steps = timeline({'date_applied': '2026-10-01', 'status': 'Interview'})

        self.assertEqual(steps[-1], {'status': 'Interview', 'date': None, 'note': 'date not recorded'})

    @patch('applications.views.get_application_collection')
    def test_edit_page_shows_history(self, get_collection):
        application_id = ObjectId()
        get_collection.return_value.find_one.return_value = {
            '_id': application_id, 'owner_id': owner_key_for(self.user), 'company': 'Acme', 'role': 'Engineer',
            'date_applied': '2026-11-01', 'status': 'Interview',
            'status_history': [
                {'status': 'Applied', 'changed_at': datetime(2026, 11, 1, 4, tzinfo=timezone.utc), 'source': 'created'},
                {'status': 'Interview', 'changed_at': datetime(2026, 11, 9, 4, tzinfo=timezone.utc), 'source': 'changed'},
            ],
        }

        response = self.client.get(reverse('application-edit-page', args=[application_id]))

        self.assertContains(response, 'Status history')
        self.assertContains(response, '9 Nov 2026')


class ProgressStatsTests(TestCase):
    today = date(2026, 12, 1)

    def entry(self, status, day, source='changed'):
        return {'status': status, 'changed_at': datetime(2026, 11, day, 4, tzinfo=timezone.utc), 'source': source}

    def test_rates_reply_time_and_recent_count(self):
        from .history import progress_stats

        stats = progress_stats([
            {'status': 'Interview', 'date_applied': '2026-11-01',
             'status_history': [self.entry('Applied', 1, 'created'), self.entry('Interview', 5)]},
            {'status': 'Rejected', 'date_applied': '2026-11-02',
             'status_history': [self.entry('Applied', 2, 'created'), self.entry('Interview', 6), self.entry('Rejected', 20)]},
            {'status': 'Rejected', 'date_applied': '2026-10-01',
             'status_history': [self.entry('Rejected', 3, 'created')]},
            {'status': 'Applied', 'date_applied': '2026-11-25'},
        ], self.today)

        self.assertEqual(stats['total'], 4)
        self.assertEqual(stats['response_rate'], 75)
        self.assertEqual(stats['interview_rate'], 50)  # The rejected one had an interview first.
        self.assertEqual(stats['average_reply_days'], 4)  # Logged-as-rejected one has no reply date.
        self.assertEqual(stats['reply_sample'], 2)
        self.assertEqual(stats['applied_last_30_days'], 2)  # 2 Nov to 1 Dec; 1 Nov is 30 days ago.

    def test_no_applications_gives_no_rates(self):
        from .history import progress_stats

        stats = progress_stats([], self.today)

        self.assertIsNone(stats['response_rate'])
        self.assertIsNone(stats['average_reply_days'])

    @patch('applications.views.get_application_collection')
    def test_overview_shows_progress(self, get_collection):
        user = User.objects.create_user(username='applicant', password='StrongPassword!42')
        self.client.force_login(user)
        get_collection.return_value.count_documents.return_value = 1
        recent = MagicMock()
        recent.sort.return_value.limit.return_value = []
        get_collection.return_value.find.side_effect = [recent, [
            {'status': 'Interview', 'date_applied': '2026-11-01',
             'status_history': [self.entry('Applied', 1, 'created'), self.entry('Interview', 8)]},
        ]]

        response = self.client.get(reverse('home'))

        self.assertContains(response, '<strong>100%</strong>response rate')
        self.assertContains(response, '1 of 1 replied · 7 days to reply')


SAMPLE_CV_TEXT = (
    'Data Intern at Riverbend Retail.\n'
    '- Wrote SQL queries with joins and window functions to build weekly sales reports.\n'
    'Skills: SQL, Python (pandas), Excel'
)


class CvPageTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='applicant', password='StrongPassword!42')
        self.client.force_login(self.user)

    @patch('applications.views.get_cv', return_value=None)
    def test_page_explains_how_the_cv_is_used(self, _get_cv):
        response = self.client.get(reverse('cv-page'))

        self.assertContains(response, 'Sent to the AI provider only when you compare it')
        self.assertContains(response, 'Deleting it also deletes its comparisons.')
        self.assertContains(response, 'name="cv_text"')

    @patch('applications.views.save_cv')
    @patch('applications.views.get_cv', return_value=None)
    def test_saves_cv_for_the_user(self, _get_cv, save_cv):
        response = self.client.post(reverse('cv-page'), {'action': 'save', 'cv_text': '  My CV text  '})

        self.assertRedirects(response, reverse('cv-page'), fetch_redirect_response=False)
        save_cv.assert_called_once_with(owner_key_for(self.user), 'My CV text')

    @patch('applications.views.save_cv')
    @patch('applications.views.get_cv', return_value=None)
    def test_rejects_empty_and_oversized_cv(self, _get_cv, save_cv):
        self.assertContains(self.client.post(reverse('cv-page'), {'action': 'save', 'cv_text': '  '}),
                            'Paste your CV text before saving.')
        self.assertContains(self.client.post(reverse('cv-page'), {'action': 'save', 'cv_text': 'x' * 20_001}),
                            'Your CV is too long.')
        save_cv.assert_not_called()

    @patch('applications.views.delete_cv')
    def test_delete_removes_cv(self, delete_cv):
        self.client.post(reverse('cv-page'), {'action': 'delete'})

        delete_cv.assert_called_once_with(owner_key_for(self.user))

    @override_settings(DEMO_MODE=True, DEMO_USERNAME='applicant')
    @patch('applications.views.save_cv')
    @patch('applications.views.delete_cv')
    @patch('applications.views.get_cv', return_value={'cv_text': 'Sample CV'})
    def test_demo_cv_cannot_be_changed(self, _get_cv, delete_cv, save_cv):
        self.client.post(reverse('cv-page'), {'action': 'save', 'cv_text': 'A real person\'s CV'})
        self.client.post(reverse('cv-page'), {'action': 'delete'})
        response = self.client.get(reverse('cv-page'))

        save_cv.assert_not_called()
        delete_cv.assert_not_called()
        self.assertContains(response, 'fictional sample CV')
        self.assertNotContains(response, 'name="cv_text"')

    def test_requires_login(self):
        self.client.logout()
        self.assertEqual(self.client.get(reverse('cv-page')).status_code, 302)


class CvStorageTests(TestCase):
    @patch('applications.cv.get_application_collection')
    @patch('applications.cv.get_profile_collection')
    def test_deleting_cv_also_deletes_comparisons(self, profiles, applications):
        from .cv import delete_cv

        delete_cv('owner-1')

        profiles.return_value.delete_one.assert_called_once_with({'owner_id': 'owner-1'})
        applications.return_value.update_many.assert_called_once_with(
            {'owner_id': 'owner-1', 'cv_match': {'$exists': True}}, {'$unset': {'cv_match': ''}},
        )

    def test_unsupported_evidence_is_dropped(self):
        from .cv import verified_match

        result = verified_match(SAMPLE_CV_TEXT, {
            'fit_summary': 'Good fit.',
            'matched': [
                {'requirement': 'SQL', 'evidence': 'Wrote SQL queries with joins and   window functions'},
                {'requirement': 'Power BI', 'evidence': 'Built Power BI dashboards for executives'},
            ],
            'missing': ['Power BI'],
            'model': 'test-model',
        })

        self.assertEqual([item['requirement'] for item in result['matched']], ['SQL'])
        self.assertEqual(result['dropped'], 1)

    def test_fingerprint_changes_with_the_cv(self):
        from .cv import fingerprint

        self.assertEqual(fingerprint('My CV '), fingerprint('My CV'))
        self.assertNotEqual(fingerprint('My CV'), fingerprint('My new CV'))


class CvMatchApiTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='applicant', password='StrongPassword!42')
        self.client.force_login(self.user)
        self.application_id = ObjectId()
        self.document = {
            '_id': self.application_id, 'owner_id': owner_key_for(self.user), 'company': 'Acme',
            'role': 'Analyst', 'date_applied': '2026-11-01', 'status': 'Applied',
            'job_description': 'We need SQL and Power BI.',
        }

    def post(self):
        return self.client.post(reverse('application-cv-match', args=[self.application_id]))

    @patch('applications.views.get_cv', return_value=None)
    @patch('applications.views.get_application_collection')
    def test_requires_a_saved_cv(self, get_collection, _get_cv):
        get_collection.return_value.find_one.return_value = self.document

        response = self.post()

        self.assertEqual(response.status_code, 400)
        self.assertIn('Add your CV first', response.json()['detail'])

    @patch('applications.views.match_cv')
    @patch('applications.views.get_cv', return_value={'cv_text': SAMPLE_CV_TEXT})
    @patch('applications.views.get_application_collection')
    def test_requires_a_job_description(self, get_collection, _get_cv, match_cv):
        get_collection.return_value.find_one.return_value = {**self.document, 'job_description': ''}

        response = self.post()

        self.assertEqual(response.status_code, 400)
        match_cv.assert_not_called()

    @patch('applications.views.match_cv')
    @patch('applications.views.get_cv', return_value={'cv_text': SAMPLE_CV_TEXT})
    @patch('applications.views.get_application_collection')
    def test_saves_verified_comparison(self, get_collection, _get_cv, match_cv):
        get_collection.return_value.find_one.return_value = self.document
        match_cv.return_value = {
            'fit_summary': 'Strong on SQL; no Power BI.',
            'matched': [
                {'requirement': 'SQL', 'evidence': 'Skills: SQL, Python (pandas), Excel'},
                {'requirement': 'Power BI', 'evidence': 'Expert in Power BI'},
            ],
            'missing': ['Power BI'],
            'model': 'test-model',
        }

        response = self.post()

        self.assertEqual(response.status_code, 200)
        match_cv.assert_called_once_with(SAMPLE_CV_TEXT, 'We need SQL and Power BI.')
        saved = get_collection.return_value.update_one.call_args.args[1]['$set']['cv_match']
        self.assertEqual([item['requirement'] for item in saved['matched']], ['SQL'])
        self.assertEqual(saved['dropped'], 1)
        self.assertEqual(saved['model'], 'test-model')
        self.assertIn('cv_fingerprint', saved)
        self.assertEqual(response.json()['cv_match']['matched'][0]['requirement'], 'SQL')

    @patch('applications.views.get_cv', return_value={'cv_text': SAMPLE_CV_TEXT})
    @patch('applications.views.get_application_collection')
    def test_cannot_compare_another_users_application(self, get_collection, _get_cv):
        get_collection.return_value.find_one.return_value = None

        self.assertEqual(self.post().status_code, 404)

    @patch('applications.views.get_cv')
    @patch('applications.views.get_application_collection')
    def test_edit_page_flags_comparison_from_an_older_cv(self, get_collection, get_cv):
        from .cv import fingerprint

        get_cv.return_value = {'cv_text': 'My updated CV'}
        get_collection.return_value.find_one.return_value = {**self.document, 'cv_match': {
            'fit_summary': 'Fair fit.', 'matched': [{'requirement': 'SQL', 'evidence': 'SQL'}],
            'missing': [], 'model': 'test-model', 'cv_fingerprint': fingerprint('My old CV'),
        }}

        response = self.client.get(reverse('application-edit-page', args=[self.application_id]))

        self.assertContains(response, 'Your CV has changed since this comparison.')
        self.assertContains(response, 'Compare again')

    @patch('applications.views.get_cv', return_value=None)
    @patch('applications.views.get_application_collection')
    def test_changing_job_description_clears_comparison(self, get_collection, _get_cv):
        get_collection.return_value.find_one.return_value = self.document

        self.client.post(reverse('application-edit-page', args=[self.application_id]), {
            'company': 'Acme', 'role': 'Analyst', 'date_applied': '2026-11-01', 'status': 'Applied',
            'job_description': 'A different description.',
        })

        update = get_collection.return_value.update_one.call_args.args[1]['$set']
        self.assertIsNone(update['cv_match'])
        self.assertIsNone(update['ai_analysis'])


@override_settings(GEMINI_API_KEY='test-key', GEMINI_MODEL='test-model', GEMINI_FALLBACK_MODEL='')
class MatchCvServiceTests(TestCase):
    @patch('applications.ai_service.genai.Client')
    def test_sends_cv_and_job_and_limits_summary(self, gemini_client):
        from .ai_service import CV_FIT_SUMMARY_WORDS, match_cv

        gemini_client.return_value.models.generate_content.return_value = SimpleNamespace(text=json.dumps({
            'fit_summary': ' '.join(['word'] * 80) + '.',
            'matched': [{'requirement': 'SQL', 'evidence': 'SQL'}, {'requirement': '', 'evidence': 'x'}],
            'missing': ['Power BI', 42],
        }))

        result = match_cv('My CV mentions SQL', 'Job needs SQL and Power BI')

        call = gemini_client.return_value.models.generate_content.call_args.kwargs
        self.assertIn('My CV mentions SQL', call['contents'])
        self.assertIn('Job needs SQL and Power BI', call['contents'])
        self.assertIn('exact quote from the CV', call['config'].system_instruction)
        self.assertLessEqual(len(result['fit_summary'].split()), CV_FIT_SUMMARY_WORDS)
        self.assertEqual(result['matched'], [{'requirement': 'SQL', 'evidence': 'SQL'}])
        self.assertEqual(result['missing'], ['Power BI'])
        self.assertEqual(result['model'], 'test-model')


class VersionedAssetTests(TestCase):
    def test_scripts_and_styles_carry_a_version(self):
        from django.template import Context, Template

        html = Template("{% load assets %}{% asset 'applications/board.js' %}|{% asset 'css/app.css' %}").render(Context())

        board, css = html.split('|')
        self.assertRegex(board, r'^/static/applications/board\.js\?v=\d+$')
        self.assertRegex(css, r'^/static/css/app\.css\?v=\d+$')

    @patch('applications.views.get_application_collection')
    def test_board_page_uses_versioned_scripts(self, get_collection):
        user = User.objects.create_user(username='applicant', password='StrongPassword!42')
        self.client.force_login(user)
        get_collection.return_value.count_documents.return_value = 0

        response = self.client.get(reverse('kanban-board'))

        self.assertRegex(response.content.decode(), r'applications/application-filters\.js\?v=\d+')
        self.assertNotContains(response, 'app.css?v=13')


def _make_pdf(text_lines):
    """A small, valid one-page PDF containing the given lines of text."""
    stream = 'BT /F1 12 Tf 72 720 Td 14 TL ' + ' '.join(
        f"({line.replace('(', '').replace(')', '')}) Tj T*" for line in text_lines
    ) + ' ET'
    objects = [
        '<< /Type /Catalog /Pages 2 0 R >>',
        '<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
        '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R '
        '/Resources << /Font << /F1 5 0 R >> >> >>',
        f'<< /Length {len(stream)} >>\nstream\n{stream}\nendstream',
        '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
    ]
    output = '%PDF-1.4\n'
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(output))
        output += f'{number} 0 obj\n{body}\nendobj\n'
    xref_at = len(output)
    output += f'xref\n0 {len(objects) + 1}\n0000000000 65535 f \n'
    output += ''.join(f'{offset:010d} 00000 n \n' for offset in offsets)
    output += f'trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_at}\n%%EOF\n'
    return output.encode('latin-1')


def _make_docx(paragraphs, document_xml=None):
    """A minimal .docx (a zip with word/document.xml) containing the given paragraphs."""
    from xml.sax.saxutils import escape

    namespace = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
    if document_xml is None:
        body = ''.join(
            '<w:p>' + ''.join(
                '<w:r><w:tab/></w:r>' if part == '\t' else f'<w:r><w:t>{escape(part)}</w:t></w:r>' for part in paragraph
            ) + '</w:p>'
            for paragraph in paragraphs
        )
        document_xml = f'<w:document xmlns:w="{namespace}"><w:body>{body}</w:body></w:document>'
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('[Content_Types].xml', '<Types/>')
        archive.writestr('word/document.xml', document_xml)
    return buffer.getvalue()


class CvFileReadingTests(TestCase):
    def upload(self, name, data):
        from django.core.files.uploadedfile import SimpleUploadedFile

        return SimpleUploadedFile(name, data)

    def test_reads_text_from_a_pdf(self):
        from .cv_files import extract_cv_text

        text = extract_cv_text(self.upload('cv.pdf', _make_pdf(['Aisyah Kamal', 'Skills: SQL, Python'])))

        self.assertIn('Aisyah Kamal', text)
        self.assertIn('Skills: SQL, Python', text)

    def test_reads_text_from_a_word_file(self):
        from .cv_files import extract_cv_text

        text = extract_cv_text(self.upload('cv.docx', _make_docx([
            ['Aisyah ', 'Kamal'], [], [], [], ['Skills', '\t', 'SQL & Python'],
        ])))

        self.assertEqual(text, 'Aisyah Kamal\n\nSkills SQL & Python')

    def test_checks_the_content_not_the_file_name(self):
        from .cv_files import CvFileError, extract_cv_text

        with self.assertRaisesMessage(CvFileError, 'Upload a PDF or Word (.docx) file'):
            extract_cv_text(self.upload('cv.pdf', b'Just some text pretending to be a PDF'))

    def test_rejects_files_over_2_mb(self):
        from .cv_files import CvFileError, extract_cv_text

        with self.assertRaisesMessage(CvFileError, 'larger than 2 MB'):
            extract_cv_text(self.upload('cv.pdf', b'%PDF' + b'0' * (2 * 1024 * 1024)))

    def test_pdf_without_text_suggests_pasting(self):
        from pypdf import PdfWriter

        from .cv_files import CvFileError, extract_cv_text

        writer = PdfWriter()
        writer.add_blank_page(width=612, height=792)
        buffer = io.BytesIO()
        writer.write(buffer)

        with self.assertRaisesMessage(CvFileError, 'It may be a scanned image'):
            extract_cv_text(self.upload('scan.pdf', buffer.getvalue()))

    def test_password_protected_pdf_is_explained(self):
        from pypdf import PdfReader, PdfWriter

        from .cv_files import CvFileError, extract_cv_text

        writer = PdfWriter(clone_from=PdfReader(io.BytesIO(_make_pdf(['Secret CV']))))
        writer.encrypt('password')
        buffer = io.BytesIO()
        writer.write(buffer)

        with self.assertRaisesMessage(CvFileError, 'password-protected'):
            extract_cv_text(self.upload('locked.pdf', buffer.getvalue()))

    def test_word_file_that_expands_hugely_is_refused(self):
        from .cv_files import CvFileError, extract_cv_text

        huge = _make_docx([], document_xml='<w:document>' + ' ' * (11 * 1024 * 1024) + '</w:document>')
        self.assertLess(len(huge), 2 * 1024 * 1024)  # Small to upload...

        with self.assertRaisesMessage(CvFileError, 'too large to read'):  # ...but refused before expanding.
            extract_cv_text(self.upload('bomb.docx', huge))


class CvUploadPageTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='applicant', password='StrongPassword!42')
        self.client.force_login(self.user)

    def upload(self, data, name='cv.pdf'):
        from django.core.files.uploadedfile import SimpleUploadedFile

        return self.client.post(reverse('cv-page'), {'action': 'upload', 'cv_file': SimpleUploadedFile(name, data)})

    @patch('applications.views.save_cv')
    @patch('applications.views.get_cv', return_value=None)
    def test_upload_fills_the_text_box_without_saving(self, _get_cv, save_cv):
        response = self.upload(_make_pdf(['Aisyah Kamal', 'Skills: SQL']))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Check it below')
        self.assertContains(response, 'Aisyah Kamal')
        self.assertIn('Skills: SQL', response.context['cv_text'])
        save_cv.assert_not_called()

    @patch('applications.views.get_cv', return_value={'cv_text': 'Saved CV text'})
    def test_unreadable_upload_keeps_the_saved_cv_and_explains(self, _get_cv):
        response = self.upload(b'not a cv file', name='cv.png')

        self.assertContains(response, 'Upload a PDF or Word (.docx) file')
        self.assertEqual(response.context['cv_text'], 'Saved CV text')

    @patch('applications.views.get_cv', return_value=None)
    def test_page_offers_drag_and_drop(self, _get_cv):
        response = self.client.get(reverse('cv-page'))

        self.assertContains(response, 'Drop your CV here')
        self.assertContains(response, 'enctype="multipart/form-data"')
        self.assertContains(response, 'Only the text is kept.')

    @override_settings(DEMO_MODE=True, DEMO_USERNAME='applicant')
    @patch('applications.views.extract_cv_text')
    @patch('applications.views.get_cv', return_value={'cv_text': 'Sample CV'})
    def test_demo_account_cannot_upload(self, _get_cv, extract):
        self.upload(_make_pdf(['Someone real']))

        extract.assert_not_called()


class WeeklyActivityTests(TestCase):
    def test_counts_applications_and_first_replies_per_week(self):
        from .history import weekly_activity

        today = date(2026, 12, 2)  # A Wednesday; the last week starts Monday 30 Nov.
        weeks = weekly_activity([
            {'date_applied': '2026-11-30', 'status_history': []},
            {'date_applied': '2026-11-24', 'status_history': [
                {'status': 'Applied', 'changed_at': datetime(2026, 11, 24, 4, tzinfo=timezone.utc), 'source': 'created'},
                {'status': 'Interview', 'changed_at': datetime(2026, 12, 1, 4, tzinfo=timezone.utc), 'source': 'changed'},
                {'status': 'Offer', 'changed_at': datetime(2026, 12, 2, 4, tzinfo=timezone.utc), 'source': 'changed'},
            ]},
            {'date_applied': '2026-09-01', 'status_history': []},  # Older than six weeks.
        ], today)

        self.assertEqual(len(weeks), 6)
        self.assertEqual(weeks[0]['start'], date(2026, 10, 26))
        self.assertEqual(weeks[-1]['start'], date(2026, 11, 30))
        self.assertEqual((weeks[-1]['applied'], weeks[-1]['replies']), (1, 1))  # Only the first reply counts.
        self.assertEqual((weeks[-2]['applied'], weeks[-2]['replies']), (1, 0))
        self.assertEqual(sum(week['applied'] for week in weeks), 2)
        self.assertEqual(weeks[-1]['applied_height'], 100)

    def test_empty_weeks_have_zero_height(self):
        from .history import weekly_activity

        weeks = weekly_activity([], date(2026, 12, 2))

        self.assertTrue(all(week['applied_height'] == 0 and week['replies_height'] == 0 for week in weeks))


class InterfaceHelperTests(TestCase):
    @patch('applications.templatetags.ui.timezone.localdate', return_value=date(2026, 12, 2))
    def test_short_dates(self, _localdate):
        from .templatetags.ui import short_date

        self.assertEqual(short_date('2026-11-20'), '20 Nov')
        self.assertEqual(short_date('2025-12-31'), '31 Dec 2025')
        self.assertEqual(short_date(date(2026, 1, 5)), '5 Jan')
        self.assertEqual(short_date(None), '')
        self.assertEqual(short_date('not a date'), 'not a date')

    def test_icons_are_hidden_from_screen_readers(self):
        from .templatetags.ui import icon

        html = icon('overview')

        self.assertIn('aria-hidden="true"', html)
        self.assertIn('<svg class="icon"', html)
