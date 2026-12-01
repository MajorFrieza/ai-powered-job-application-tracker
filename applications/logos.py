"""Find a company's logo from its website, for the small mark on application cards.

Order: the icon the company's own site declares (largest first, usually a sharp 180px touch
icon), then DuckDuckGo's and Google's icon services. The services return a generic placeholder
with a 404 status for unknown sites, which a browser would still display, so they are only
accepted when they report success. All requests use the safe fetcher from autofill, and the
result, including "no logo", is cached.
"""

import re
import time
from html.parser import HTMLParser
from urllib.parse import quote, urljoin

from django.core.cache import cache

from .autofill import AutofillError, fetch_image, fetch_page_and_url


CACHE_SECONDS = 7 * 24 * 60 * 60
# Logos are decoration: give up quickly rather than hold up the server.
LOGO_TIMEOUTS = (3, 4)  # Seconds to connect, seconds to read.
LOGO_TIME_BUDGET_SECONDS = 10
_MISSING = 'missing'


class _IconLinks(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.icons = []

    def handle_starttag(self, tag, attrs):
        if tag != 'link':
            return
        attributes = dict(attrs)
        rel = (attributes.get('rel') or '').lower().split()
        href = attributes.get('href')
        if not href or not ({'icon', 'apple-touch-icon', 'apple-touch-icon-precomposed'} & set(rel)):
            return
        if href.lower().split('?')[0].endswith('.svg') or 'svg' in (attributes.get('type') or ''):
            return  # SVG is not served from this site; see fetch_image.
        size = 0
        match = re.search(r'(\d+)x\d+', attributes.get('sizes') or '')
        if match:
            size = int(match.group(1))
        elif 'apple-touch-icon' in rel or 'apple-touch-icon-precomposed' in rel:
            size = 180  # The usual size when a touch icon does not state one.
        self.icons.append((size, href))


def _site_icon_urls(domain):
    """Icon addresses declared by the company's home page, largest first."""
    try:
        final_url, page = fetch_page_and_url(f'https://{domain}/', timeouts=LOGO_TIMEOUTS)
    except AutofillError:
        return [f'https://{domain}/apple-touch-icon.png']
    parser = _IconLinks()
    parser.feed(page[:300_000])
    icons = sorted(parser.icons, key=lambda icon: icon[0], reverse=True)
    urls = [urljoin(final_url, href) for _size, href in icons[:3]]
    urls.append(urljoin(final_url, '/apple-touch-icon.png'))
    return list(dict.fromkeys(url for url in urls if url.startswith(('https://', 'http://'))))


def _service_urls(domain):
    encoded = quote(domain)
    return [
        f'https://icons.duckduckgo.com/ip3/{encoded}.ico',
        f'https://www.google.com/s2/favicons?domain={encoded}&sz=128',
    ]


def find_logo(domain):
    """Return (content_type, image_bytes) for the domain's logo, or None. Cached."""
    key = f'company-logo:{domain}'
    cached = cache.get(key)
    if cached == _MISSING:
        return None
    if cached:
        return cached

    deadline = time.monotonic() + LOGO_TIME_BUDGET_SECONDS
    candidates = _site_icon_urls(domain)
    # Always leave the quick icon services a chance, even when the company site was slow.
    services = _service_urls(domain)
    for index, url in enumerate([*candidates, *services]):
        if index < len(candidates) and time.monotonic() > deadline:
            continue
        try:
            logo = fetch_image(url, timeouts=LOGO_TIMEOUTS)
        except AutofillError:
            continue
        cache.set(key, logo, CACHE_SECONDS)
        return logo
    cache.set(key, _MISSING, CACHE_SECONDS)
    return None
