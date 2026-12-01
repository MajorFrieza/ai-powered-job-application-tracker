"""{% asset 'path' %}: a static file's URL with a version that changes whenever the file does.

Browsers keep scripts and stylesheets in their cache, so without a version they can run an old
copy of one script next to a new copy of another. The version is the file's modification time.
"""

import os

from django import template
from django.conf import settings
from django.contrib.staticfiles import finders
from django.templatetags.static import static

register = template.Library()
_versions = {}


@register.simple_tag
def asset(path):
    version = None if settings.DEBUG else _versions.get(path)
    if version is None:
        found = finders.find(path)
        version = str(int(os.path.getmtime(found))) if found else ''
        _versions[path] = version
    url = static(path)
    return f'{url}?v={version}' if version else url
