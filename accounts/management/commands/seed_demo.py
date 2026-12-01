from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.management.base import BaseCommand, CommandError
from pymongo.errors import PyMongoError

from accounts.demo import reset_demo_account
from applications.mongo import get_application_collection


class Command(BaseCommand):
    help = 'Create the demo user and reset its applications to the sample set.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--strict',
            action='store_true',
            help='Fail if the database is unavailable. By default a warning is printed instead, '
                 'so a database outage does not stop the web server from starting.',
        )

    def handle(self, *args, **options):
        if not settings.DEMO_MODE:
            self.stdout.write('DJANGO_DEMO_MODE is off; skipping the demo account.')
            return
        try:
            count = reset_demo_account(get_application_collection())
        except (ImproperlyConfigured, PyMongoError) as error:
            message = f'Could not reset the demo account: {error}'
            if options['strict']:
                raise CommandError(message) from error
            self.stderr.write(self.style.WARNING(message))
            return
        self.stdout.write(self.style.SUCCESS(f'Demo account "{settings.DEMO_USERNAME}" reset with {count} applications.'))
