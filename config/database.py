"""Choose the database for Django's user accounts and sessions.

Job applications live in MongoDB either way. Accounts use SQLite by default; set DATABASE_URL
(for example a free hosted Postgres database) so they survive restarts on hosts that wipe the
disk, such as Render's free tier.
"""

import dj_database_url


def accounts_database(database_url, base_dir, debug):
    if database_url:
        return dj_database_url.parse(
            database_url,
            conn_max_age=600,
            conn_health_checks=True,
            # Hosted databases require encrypted connections; local test databases may not.
            ssl_require=not debug,
        )
    return {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': base_dir / 'db.sqlite3',
    }
