from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from pymongo import MongoClient


_client = None


def _database():
    global _client

    if not settings.MONGODB_URI:
        raise ImproperlyConfigured('Set MONGODB_URI in your .env file to use the applications API.')

    if _client is None:
        # tz_aware: dates come back marked as UTC, so they display in the local time zone.
        _client = MongoClient(settings.MONGODB_URI, serverSelectionTimeoutMS=5000, tz_aware=True)

    return _client[settings.MONGODB_DATABASE]


def get_application_collection():
    return _database()['applications']


def get_profile_collection():
    """One document per user: {owner_id, cv_text, updated_at}."""
    return _database()['profiles']
