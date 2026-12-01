"""Normalize a company website that a user types into a bare domain."""

import re
from urllib.parse import urlsplit


_LABEL = re.compile(r'^(?!-)[a-z0-9-]{1,63}(?<!-)$')


class InvalidDomain(ValueError):
    pass


def normalize_domain(value):
    """Turn what a user types ("https://www.DHL.com/my-en", "dhl.com") into a bare domain."""
    value = (value or '').strip().lower()
    if not value:
        return ''
    if '://' not in value:
        value = f'https://{value}'
    try:
        host = urlsplit(value).hostname or ''
    except ValueError as error:
        raise InvalidDomain from error
    host = host.removeprefix('www.').rstrip('.')
    try:
        host = host.encode('idna').decode('ascii')
    except UnicodeError as error:
        raise InvalidDomain from error
    labels = host.split('.')
    if len(host) > 253 or len(labels) < 2 or not all(_LABEL.match(label) for label in labels):
        raise InvalidDomain
    if labels[-1].isdigit():
        raise InvalidDomain  # An IP address, not a website name.
    return host
