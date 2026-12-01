"""The user's CV, and checking CV comparisons against it.

The CV is stored in MongoDB (one profile document per user) and sent to the AI provider only
when the user asks for a comparison. Deleting the CV also deletes every comparison made from it,
because those contain quotes from the CV.
"""

import hashlib
from datetime import datetime, timezone

from .autofill import _appears_in, _normalize
from .mongo import get_application_collection, get_profile_collection


MAX_CV_CHARACTERS = 20_000


def fingerprint(cv_text):
    """Short hash of the CV, saved with each comparison to tell when the CV has since changed."""
    return hashlib.sha256(cv_text.strip().encode('utf-8')).hexdigest()[:16]


def get_cv(owner_id):
    profile = get_profile_collection().find_one({'owner_id': owner_id}, {'cv_text': 1, 'updated_at': 1})
    return profile if profile and profile.get('cv_text') else None


def save_cv(owner_id, cv_text):
    get_profile_collection().update_one(
        {'owner_id': owner_id},
        {'$set': {'cv_text': cv_text.strip(), 'updated_at': datetime.now(timezone.utc)}},
        upsert=True,
    )


def delete_cv(owner_id):
    get_profile_collection().delete_one({'owner_id': owner_id})
    get_application_collection().update_many(
        {'owner_id': owner_id, 'cv_match': {'$exists': True}}, {'$unset': {'cv_match': ''}},
    )


def verified_match(cv_text, result):
    """Keep only matched requirements whose quoted evidence really appears in the CV."""
    normalized_cv = _normalize(cv_text)
    matched = [item for item in result['matched'] if _appears_in(item['evidence'], normalized_cv)]
    return {**result, 'matched': matched, 'dropped': len(result['matched']) - len(matched)}
