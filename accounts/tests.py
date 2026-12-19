from datetime import date
from io import StringIO
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse


class AuthenticationTests(TestCase):
    def test_signup_creates_user_and_redirects_to_login(self):
        response = self.client.post(
            reverse('signup'),
            {
                'username': 'newapplicant',
                'email': 'applicant@example.com',
                'password1': 'StrongPassword!42',
                'password2': 'StrongPassword!42',
            },
        )

        self.assertRedirects(response, reverse('login'))
        self.assertTrue(User.objects.filter(username='newapplicant').exists())

    def test_signup_page_is_short_but_still_explains_broken_rules(self):
        page = self.client.get(reverse('signup'))
        self.assertContains(page, 'At least 8 characters.')
        self.assertNotContains(page, '150 characters or fewer')
        self.assertContains(page, 'data-password-toggle', count=2)

        response = self.client.post(reverse('signup'), {
            'username': 'bad name', 'email': '', 'password1': '12345678', 'password2': '12345678',
        })
        self.assertContains(response, 'Enter a valid username.')
        self.assertContains(response, 'This password is too common.')
        self.assertContains(response, 'This password is entirely numeric.')
        self.assertFalse(User.objects.exists())

    def test_login_and_logout(self):
        User.objects.create_user(username='applicant', password='StrongPassword!42')

        login_response = self.client.post(
            reverse('login'),
            {'username': 'applicant', 'password': 'StrongPassword!42'},
        )
        self.assertRedirects(login_response, reverse('home'), fetch_redirect_response=False)

        logout_response = self.client.post(reverse('logout'))
        self.assertRedirects(logout_response, reverse('login'))


class OwnerKeyTests(TestCase):
    def test_each_user_gets_a_distinct_random_key(self):
        from .models import owner_key_for

        first = User.objects.create_user(username='first', password='StrongPassword!42')
        second = User.objects.create_user(username='second', password='StrongPassword!42')

        self.assertNotEqual(owner_key_for(first), owner_key_for(second))
        self.assertEqual(len(owner_key_for(first)), 32)
        self.assertEqual(owner_key_for(first), owner_key_for(User.objects.get(pk=first.pk)))

    def test_recreated_user_database_does_not_reuse_keys(self):
        from .models import owner_key_for

        old_user = User.objects.create_user(username='old', password='StrongPassword!42')
        old_key = owner_key_for(old_user)
        User.objects.all().delete()
        new_user = User.objects.create_user(username='new', password='StrongPassword!42')

        # The key is random, not derived from the numeric ID that a reset database reuses.
        self.assertNotEqual(owner_key_for(new_user), old_key)
        self.assertNotEqual(owner_key_for(new_user), str(new_user.pk))


@override_settings(DEMO_MODE=True, DEMO_USERNAME='demo')
class DemoAccountTests(TestCase):
    def test_demo_button_logs_in_to_demo_account(self):
        response = self.client.post(reverse('demo-login'))

        self.assertRedirects(response, reverse('home'), fetch_redirect_response=False)
        demo = User.objects.get(username='demo')
        self.assertFalse(demo.has_usable_password())
        self.assertEqual(int(self.client.session['_auth_user_id']), demo.pk)

    def test_demo_login_requires_post(self):
        self.assertEqual(self.client.get(reverse('demo-login')).status_code, 405)

    @override_settings(DEMO_MODE=False)
    def test_demo_login_is_unavailable_when_demo_mode_is_off(self):
        self.assertEqual(self.client.post(reverse('demo-login')).status_code, 404)
        self.assertFalse(User.objects.filter(username='demo').exists())

    def test_demo_username_cannot_be_registered(self):
        response = self.client.post(reverse('signup'), {
            'username': 'Demo', 'email': 'x@example.com',
            'password1': 'StrongPassword!42', 'password2': 'StrongPassword!42',
        })

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'This username is reserved')
        self.assertFalse(User.objects.filter(username__iexact='demo').exists())

    def test_landing_and_login_pages_offer_the_demo(self):
        self.assertContains(self.client.get(reverse('home')), 'Try the demo')
        self.assertContains(self.client.get(reverse('login')), 'Try the demo')

    @override_settings(DEMO_MODE=False)
    def test_demo_entry_is_hidden_when_demo_mode_is_off(self):
        self.assertNotContains(self.client.get(reverse('login')), 'Try the demo')

    @patch('applications.views.get_application_collection')
    def test_demo_user_sees_shared_account_banner(self, get_collection):
        get_collection.return_value.count_documents.return_value = 0
        self.client.post(reverse('demo-login'))

        self.assertContains(self.client.get(reverse('home')), 'Shared demo with sample data')

    @patch('applications.views.get_application_collection')
    def test_theme_button_is_only_shown_inside_the_app(self, get_collection):
        get_collection.return_value.count_documents.return_value = 0
        self.assertNotContains(self.client.get(reverse('home')), 'data-theme-toggle')
        self.client.post(reverse('demo-login'))

        # One button in the desktop sidebar and one in the phone header.
        self.assertContains(self.client.get(reverse('home')), 'data-theme-toggle', count=2)

    @patch('accounts.management.commands.seed_demo.get_application_collection')
    def test_seed_demo_replaces_demo_applications(self, get_collection):
        from .demo import SAMPLE_APPLICATIONS
        from .models import owner_key_for

        call_command('seed_demo', stdout=StringIO())

        collection = get_collection.return_value
        demo_key = owner_key_for(User.objects.get(username='demo'))
        collection.delete_many.assert_called_once_with({'owner_id': demo_key})
        documents = collection.insert_many.call_args.args[0]
        self.assertEqual(len(documents), len(SAMPLE_APPLICATIONS))
        self.assertTrue(all(document['owner_id'] == demo_key for document in documents))
        self.assertTrue(all(document['ai_analysis'] is None for document in documents))
        self.assertTrue(any(document['deadline_date'] and document['status'] != 'Rejected'
                            and document['deadline_date'] < date.today().isoformat() for document in documents))

    @patch('accounts.management.commands.seed_demo.get_application_collection')
    def test_seed_demo_warns_instead_of_failing_when_database_is_down(self, get_collection):
        from pymongo.errors import ServerSelectionTimeoutError

        get_collection.return_value.delete_many.side_effect = ServerSelectionTimeoutError('down')
        errors = StringIO()

        call_command('seed_demo', stdout=StringIO(), stderr=errors)

        self.assertIn('Could not reset the demo account', errors.getvalue())


class AccountsDatabaseTests(TestCase):
    def test_sqlite_is_used_without_database_url(self):
        from pathlib import Path

        from config.database import accounts_database

        database = accounts_database(None, Path('/app'), debug=True)

        self.assertEqual(database['ENGINE'], 'django.db.backends.sqlite3')
        self.assertEqual(database['NAME'], Path('/app') / 'db.sqlite3')

    def test_postgres_url_is_used_with_encryption_when_hosted(self):
        from pathlib import Path

        from config.database import accounts_database

        database = accounts_database('postgresql://folio:secret@db.example.com:5432/folio', Path('/app'), debug=False)

        self.assertEqual(database['ENGINE'], 'django.db.backends.postgresql')
        self.assertEqual(database['HOST'], 'db.example.com')
        self.assertEqual(database['NAME'], 'folio')
        self.assertEqual(database['OPTIONS'].get('sslmode'), 'require')
