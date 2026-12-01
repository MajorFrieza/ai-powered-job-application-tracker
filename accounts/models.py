import uuid

from django.conf import settings
from django.db import models


def new_owner_key():
    return uuid.uuid4().hex


class AccountProfile(models.Model):
    """Links a Django user to their application records in MongoDB.

    Records are not linked by the user's numeric ID: when the SQLite user database is
    recreated (for example on a hosting platform without persistent storage), numeric IDs
    start again from 1, and a new user would otherwise see an old user's records. A random
    key is never reused.
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='account_profile',
    )
    owner_key = models.CharField(max_length=32, unique=True, default=new_owner_key, editable=False)

    def __str__(self):
        return f'Profile for {self.user}'


def owner_key_for(user):
    """Return the key that marks `user`'s records in MongoDB."""
    cached = getattr(user, '_owner_key', None)
    if cached:
        return cached
    profile, _ = AccountProfile.objects.get_or_create(user=user)
    user._owner_key = profile.owner_key
    return profile.owner_key
