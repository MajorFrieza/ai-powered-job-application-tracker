"""Fill the application form from a job posting link or pasted posting text.

Accuracy rules:
- Structured job data published by the page (schema.org JobPosting) is used first, as is.
- Otherwise the AI model is asked where each detail appears, and every value it returns is
  checked against the page text. Values that cannot be found in the text are dropped.
- The job description is always copied from the source text, never written by the model.
- Fields that describe the user's own progress (date applied, status, notes, next step) are
  never filled.

Fetching a user-supplied URL from the server is a server-side request forgery risk, so the
fetcher only allows http/https on the standard ports, refuses any host that resolves to a
non-public address, connects to the exact address it checked, re-checks every redirect, and
limits time and response size.
"""

import html
import ipaddress
import json
import re
import socket
from datetime import date
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

import certifi
import urllib3

from .ai_service import extract_job_fields
from .domains import InvalidDomain, normalize_domain
from .serializers import JOB_TYPES


MAX_RESPONSE_BYTES = 2_000_000
MAX_REDIRECTS = 4
MAX_TEXT_FOR_AI = 30_000
MAX_DESCRIPTION_CHARS = 20_000
CONNECT_TIMEOUT_SECONDS = 5
READ_TIMEOUT_SECONDS = 10
USER_AGENT = 'Mozilla/5.0 (compatible; FolioJobTracker/1.0; job posting autofill)'
ALLOWED_PORTS = {'http': 80, 'https': 443}

FIELD_LABELS = {
    'company': 'company',
    'company_website': 'company website',
    'role': 'role',
    'location': 'location',
    'job_type': 'job type',
    'deadline_date': 'application deadline',
    'job_description': 'job description',
}

PASTE_HINT = 'Paste the job text instead.'


class AutofillError(Exception):
    """A problem the user can act on. `suggest_paste` means pasting the text should work."""

    def __init__(self, message, suggest_paste=False, status_code=422):
        super().__init__(message)
        self.suggest_paste = suggest_paste
        self.status_code = status_code


# --- Fetching -------------------------------------------------------------------------------

def _public_address(host, port):
    """Resolve `host` and return one address, refusing hosts with any non-public address."""
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError) as error:
        raise AutofillError('That website could not be found. Check the link.', status_code=400) from error

    addresses = []
    for info in infos:
        address = ipaddress.ip_address(info[4][0].split('%')[0])
        if not address.is_global or address.is_multicast:
            raise AutofillError('That link points to a private or local address.', status_code=400)
        addresses.append(address)
    if not addresses:
        raise AutofillError('That website could not be found. Check the link.', status_code=400)
    ipv4 = [address for address in addresses if address.version == 4]
    return str((ipv4 or addresses)[0])


def _validate_url(url):
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    if scheme not in ALLOWED_PORTS:
        raise AutofillError('Only http and https links can be read.', status_code=400)
    if not parts.hostname:
        raise AutofillError('That link is missing a website address.', status_code=400)
    if parts.username or parts.password:
        raise AutofillError('Links with a username or password cannot be read.', status_code=400)
    try:
        port = parts.port or ALLOWED_PORTS[scheme]
    except ValueError as error:
        raise AutofillError('That link has an invalid port.', status_code=400) from error
    if port != ALLOWED_PORTS[scheme]:
        raise AutofillError('Only links on the standard web ports can be read.', status_code=400)
    return parts, scheme, parts.hostname, port


HTML_ACCEPT = 'text/html,application/xhtml+xml;q=0.9,*/*;q=0.5'


def _request_once(url, max_bytes=MAX_RESPONSE_BYTES, accept=HTML_ACCEPT, timeouts=None):
    """Make one GET request to a validated, public address. Returns (status, headers, body_bytes)."""
    parts, scheme, host, port = _validate_url(url)
    address = _public_address(host, port)
    connect_seconds, read_seconds = timeouts or (CONNECT_TIMEOUT_SECONDS, READ_TIMEOUT_SECONDS)
    timeout = urllib3.Timeout(connect=connect_seconds, read=read_seconds)
    if scheme == 'https':
        pool = urllib3.HTTPSConnectionPool(
            address, port=port, timeout=timeout, retries=False,
            cert_reqs='CERT_REQUIRED', ca_certs=certifi.where(),
            server_hostname=host, assert_hostname=host,
        )
    else:
        pool = urllib3.HTTPConnectionPool(address, port=port, timeout=timeout, retries=False)

    path = parts.path or '/'
    if parts.query:
        path = f'{path}?{parts.query}'
    headers = {
        'Host': host,
        'User-Agent': USER_AGENT,
        'Accept': accept,
        'Accept-Language': 'en',
    }
    try:
        response = pool.urlopen(
            'GET', path, headers=headers, redirect=False, retries=False,
            preload_content=False, assert_same_host=False,
        )
        try:
            chunks, total = [], 0
            while total < max_bytes:
                chunk = response.read(min(65_536, max_bytes - total))
                if not chunk:
                    break
                chunks.append(chunk)
                total += len(chunk)
            return response.status, response.headers, b''.join(chunks)
        finally:
            response.release_conn()
    except urllib3.exceptions.TimeoutError as error:
        raise AutofillError(f'That website took too long to respond. {PASTE_HINT}', suggest_paste=True) from error
    except urllib3.exceptions.SSLError as error:
        raise AutofillError('That website\'s security certificate could not be verified.') from error
    except urllib3.exceptions.HTTPError as error:
        raise AutofillError(f'That website could not be reached. {PASTE_HINT}', suggest_paste=True) from error
    finally:
        pool.close()


def fetch_page(url):
    """Fetch an HTML page, following a limited number of re-validated redirects."""
    return fetch_page_and_url(url)[1]


IMAGE_TYPES = {'image/png', 'image/jpeg', 'image/gif', 'image/webp', 'image/x-icon', 'image/vnd.microsoft.icon'}


def fetch_image(url, max_bytes=500_000, timeouts=None):
    """Fetch an image with the same safety checks as pages. Returns (content_type, bytes).

    SVG is not accepted: an SVG served from this site's own address could run scripts.
    """
    current = url
    for _ in range(MAX_REDIRECTS + 1):
        status, headers, body = _request_once(current, max_bytes=max_bytes, accept='image/*', timeouts=timeouts)
        if status in (301, 302, 303, 307, 308) and headers.get('Location'):
            current = urljoin(current, headers['Location'])
            continue
        content_type = headers.get('Content-Type', '').split(';')[0].strip().lower()
        if status != 200 or content_type not in IMAGE_TYPES or not body or len(body) >= max_bytes:
            raise AutofillError('No usable image at that address.')
        return content_type, body
    raise AutofillError('That image address redirected too many times.')


def fetch_page_and_url(url, timeouts=None):
    """Like fetch_page, but also return the final address after redirects."""
    current = url
    for _ in range(MAX_REDIRECTS + 1):
        status, headers, body = _request_once(current, timeouts=timeouts)
        if status in (301, 302, 303, 307, 308):
            location = headers.get('Location')
            if not location:
                break
            current = urljoin(current, location)
            continue
        if status in (401, 403, 429, 451, 999):
            raise AutofillError(
                f'This site does not allow automatic reading. {PASTE_HINT}', suggest_paste=True,
            )
        if status in (404, 410):
            raise AutofillError('That posting was not found. It may have closed, or the link may be wrong.')
        if status != 200:
            raise AutofillError(
                f'That website returned an error (HTTP {status}). {PASTE_HINT}', suggest_paste=True,
            )
        content_type = headers.get('Content-Type', '')
        if 'html' not in content_type.lower():
            raise AutofillError(f'That link is not a web page. {PASTE_HINT}', suggest_paste=True)
        charset_match = re.search(r'charset=([\w-]+)', content_type, re.IGNORECASE)
        encoding = charset_match.group(1) if charset_match else 'utf-8'
        try:
            return current, body.decode(encoding, errors='replace')
        except LookupError:
            return current, body.decode('utf-8', errors='replace')
    raise AutofillError(f'That link redirected too many times. {PASTE_HINT}', suggest_paste=True)


# --- Reading HTML ---------------------------------------------------------------------------

_SKIPPED_TAGS = {'script', 'style', 'noscript', 'svg', 'template', 'iframe', 'canvas'}
_BLOCK_TAGS = {
    'p', 'div', 'br', 'li', 'ul', 'ol', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'tr', 'table',
    'section', 'article', 'header', 'footer', 'main', 'aside', 'nav', 'title', 'dd', 'dt',
}


class _PageReader(HTMLParser):
    """Collect visible text and JSON-LD blocks from an HTML page."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.text_parts = []
        self.json_ld_blocks = []
        self._skip_depth = 0
        self._in_json_ld = False
        self._json_ld_parts = []

    def handle_starttag(self, tag, attrs):
        if tag == 'script' and dict(attrs).get('type', '').lower() == 'application/ld+json':
            self._in_json_ld = True
            self._json_ld_parts = []
            return
        if tag in _SKIPPED_TAGS:
            self._skip_depth += 1
        elif tag in _BLOCK_TAGS:
            self.text_parts.append('\n- ' if tag == 'li' else '\n')

    def handle_endtag(self, tag):
        if tag == 'script' and self._in_json_ld:
            self._in_json_ld = False
            self.json_ld_blocks.append(''.join(self._json_ld_parts))
            return
        if tag in _SKIPPED_TAGS and self._skip_depth:
            self._skip_depth -= 1
        elif tag in _BLOCK_TAGS:
            self.text_parts.append('\n')

    def handle_data(self, data):
        if self._in_json_ld:
            self._json_ld_parts.append(data)
        elif not self._skip_depth:
            self.text_parts.append(data)

    def text(self):
        lines = []
        for line in ''.join(self.text_parts).splitlines():
            line = ' '.join(line.split())
            if line and line != '-':
                lines.append(line)
        return '\n'.join(lines)


def read_page(page_html):
    reader = _PageReader()
    reader.feed(page_html)
    reader.close()
    return reader.text(), reader.json_ld_blocks


def html_to_text(fragment):
    text, _ = read_page(fragment)
    return text


# --- Structured data (schema.org JobPosting) ------------------------------------------------

_EMPLOYMENT_TYPES = {
    'FULL_TIME': 'Full-time',
    'PART_TIME': 'Part-time',
    'CONTRACTOR': 'Contract',
    'CONTRACT': 'Contract',
    'TEMPORARY': 'Temporary',
    'INTERN': 'Internship',
    'INTERNSHIP': 'Internship',
}


def _nodes(data):
    if isinstance(data, list):
        for item in data:
            yield from _nodes(item)
    elif isinstance(data, dict):
        yield data
        if '@graph' in data:
            yield from _nodes(data['@graph'])


def _is_job_posting(node):
    node_type = node.get('@type')
    types = node_type if isinstance(node_type, list) else [node_type]
    return 'JobPosting' in types


def _clean(value):
    if not isinstance(value, str):
        return ''
    return ' '.join(html.unescape(value).split())


def _name(value):
    if isinstance(value, dict):
        return _clean(value.get('name'))
    return _clean(value)


def _location(posting):
    places = posting.get('jobLocation') or []
    places = places if isinstance(places, list) else [places]
    labels = []
    for place in places[:3]:
        address = place.get('address') if isinstance(place, dict) else place
        if isinstance(address, dict):
            parts = [
                _clean(address.get('addressLocality')),
                _clean(address.get('addressRegion')),
                _name(address.get('addressCountry')),
            ]
            label = ', '.join(dict.fromkeys(part for part in parts if part))
        else:
            label = _clean(address)
        if label and label not in labels:
            labels.append(label)
    location = '; '.join(labels)

    location_type = posting.get('jobLocationType')
    location_types = location_type if isinstance(location_type, list) else [location_type]
    if 'TELECOMMUTE' in location_types:
        location = f'Remote ({location})' if location else 'Remote'
    return location[:120]


def _employment_type(posting):
    values = posting.get('employmentType') or []
    values = values if isinstance(values, list) else [values]
    for value in values:
        if isinstance(value, str):
            mapped = _EMPLOYMENT_TYPES.get(value.strip().upper().replace('-', '_').replace(' ', '_'))
            if mapped:
                return mapped
    return ''


def _iso_date(value):
    if not isinstance(value, str) or len(value) < 10:
        return ''
    try:
        return date.fromisoformat(value[:10]).isoformat()
    except ValueError:
        return ''


# Job sites and hiring systems: their domain is never the employer's own website.
JOB_SITE_DOMAINS = (
    'linkedin.com', 'indeed.com', 'jobstreet.com', 'glassdoor.com', 'hiredly.com', 'jobsdb.com',
    'greenhouse.io', 'lever.co', 'myworkdayjobs.com', 'workable.com', 'ashbyhq.com',
    'smartrecruiters.com', 'bamboohr.com', 'recruitee.com', 'teamtailor.com', 'python.org',
)


def company_domain(value):
    """A normalized company domain from a URL or domain, or '' if it is missing or a job site."""
    try:
        domain = normalize_domain(value if isinstance(value, str) else '')
    except InvalidDomain:
        return ''
    if any(domain == site or domain.endswith('.' + site) for site in JOB_SITE_DOMAINS):
        return ''
    return domain


def _organization_domain(organization):
    if not isinstance(organization, dict):
        return ''
    for key in ('url', 'sameAs'):
        values = organization.get(key) or []
        for value in values if isinstance(values, list) else [values]:
            domain = company_domain(value)
            if domain:
                return domain
    return ''


def fields_from_structured_data(json_ld_blocks):
    """Return fields from the first JobPosting with a title and company, or None."""
    for block in json_ld_blocks:
        try:
            data = json.loads(block.strip())
        except (json.JSONDecodeError, ValueError):
            continue
        for node in _nodes(data):
            if not _is_job_posting(node):
                continue
            fields = {
                'company': _name(node.get('hiringOrganization'))[:120],
                'company_website': _organization_domain(node.get('hiringOrganization')),
                'role': _clean(node.get('title'))[:120],
                'location': _location(node),
                'job_type': _employment_type(node),
                'deadline_date': _iso_date(node.get('validThrough')),
                'job_description': html_to_text(node.get('description') or '')[:MAX_DESCRIPTION_CHARS],
            }
            if fields['company'] and fields['role']:
                return fields
    return None


# --- AI extraction, verified against the source text ----------------------------------------

_JOB_TYPE_WORDS = {
    'Full-time': ('full-time', 'full time', 'fulltime'),
    'Part-time': ('part-time', 'part time', 'parttime'),
    'Contract': ('contract', 'contractor', 'fixed-term', 'fixed term'),
    'Temporary': ('temporary', 'temp role', 'temp position'),
    'Internship': ('intern', 'internship'),
}


def _normalize(text):
    text = text.replace('’', "'").replace('‘', "'").replace('“', '"').replace('”', '"')
    text = text.replace('–', '-').replace('—', '-').replace(' ', ' ')
    return ' '.join(text.casefold().split())


def _appears_in(value, normalized_source):
    value = _normalize(value)
    return bool(value) and value in normalized_source


def _words_pattern(words):
    tokens = [re.escape(token) for token in words.split()]
    return r'\s+'.join(tokens) if tokens else None


def _description_between(source, first_words, last_words):
    """Copy the description from `source`, from its first words to its last words, verbatim."""
    start_pattern = _words_pattern(first_words or '')
    end_pattern = _words_pattern(last_words or '')
    if not start_pattern or not end_pattern:
        return ''
    start = re.search(start_pattern, source, re.IGNORECASE)
    if not start:
        return ''
    # The first match after the start: later matches may be in unrelated page sections.
    end = re.search(end_pattern, source[start.start():], re.IGNORECASE)
    if not end:
        return ''
    description = source[start.start():start.start() + end.end()].strip()
    return description[:MAX_DESCRIPTION_CHARS]


def verified_ai_fields(source_text, extracted, today=None):
    """Keep only extracted values that can be confirmed in `source_text`."""
    today = today or date.today()
    normalized_source = _normalize(source_text)
    fields = {}

    for name, limit in (('company', 120), ('role', 120), ('location', 120)):
        value = extracted.get(name)
        if isinstance(value, str) and len(value) <= limit and _appears_in(value, normalized_source):
            fields[name] = ' '.join(value.split())

    job_type = extracted.get('job_type')
    if job_type in JOB_TYPES and any(word in normalized_source for word in _JOB_TYPE_WORDS[job_type]):
        fields['job_type'] = job_type

    deadline_text = extracted.get('deadline_text')
    deadline_date = _iso_date(extracted.get('deadline_date'))
    if deadline_date and isinstance(deadline_text, str) and _appears_in(deadline_text, normalized_source):
        year = int(deadline_date[:4])
        if today.year - 1 <= year <= today.year + 2:
            fields['deadline_date'] = deadline_date

    # The website must be written in the text, and must not be a job site.
    website = company_domain(extracted.get('company_website'))
    if website and website in normalized_source:
        fields['company_website'] = website

    description = _description_between(
        source_text,
        extracted.get('description_first_words'),
        extracted.get('description_last_words'),
    )
    if description:
        fields['job_description'] = description
    return fields


# --- Entry points ---------------------------------------------------------------------------

def _result(fields, source, job_link=''):
    fields = {name: value for name, value in fields.items() if value}
    if job_link:
        fields['job_link'] = job_link
    missing = [label for name, label in FIELD_LABELS.items() if name not in fields]
    return {'fields': fields, 'source': source, 'missing': missing}


def autofill_from_url(url, today=None):
    page_html = fetch_page(url)
    text, json_ld_blocks = read_page(page_html)

    structured = fields_from_structured_data(json_ld_blocks)
    if structured:
        return _result(structured, 'structured_data', job_link=url)

    if len(text.split()) < 40:
        raise AutofillError(
            'That page has almost no readable text. It may need a login or JavaScript. '
            f'{PASTE_HINT}',
            suggest_paste=True,
        )
    fields = verified_ai_fields(text, extract_job_fields(text[:MAX_TEXT_FOR_AI]), today=today)
    if not fields.get('company') and not fields.get('role'):
        raise AutofillError(
            'No job details could be confirmed on that page. If the site needs a login, '
            f'{PASTE_HINT[0].lower()}{PASTE_HINT[1:]}',
            suggest_paste=True,
        )
    return _result(fields, 'page_text', job_link=url)


def autofill_from_text(text, today=None):
    fields = verified_ai_fields(text, extract_job_fields(text[:MAX_TEXT_FOR_AI]), today=today)
    # The user pasted the posting, so their text is the description, copied as is.
    fields['job_description'] = text.strip()[:MAX_DESCRIPTION_CHARS]
    if not fields.get('company') and not fields.get('role'):
        raise AutofillError('No company or job title could be confirmed in that text. Fill the form in yourself.')
    return _result(fields, 'pasted_text')
