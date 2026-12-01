"""Read the text out of an uploaded CV (PDF or Word .docx). The file itself is never stored."""

import io
import re
import zipfile
from xml.etree import ElementTree

from pypdf import PdfReader
from pypdf.errors import PdfReadError

MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_PDF_PAGES = 10
# A .docx is a zip file. Refuse ones that expand to far more than a CV ever needs.
MAX_DOCX_XML_BYTES = 10 * 1024 * 1024
WORD_NAMESPACE = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'


class CvFileError(ValueError):
    """A message the user can act on."""


def _pdf_text(data):
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise CvFileError('This PDF is password-protected. Remove the password, or paste the text instead.')
        pages = reader.pages[:MAX_PDF_PAGES]
        return '\n'.join(page.extract_text() or '' for page in pages)
    except CvFileError:
        raise
    except (PdfReadError, ValueError, KeyError, TypeError) as error:
        raise CvFileError('This PDF could not be read. Paste the text instead.') from error


def _docx_text(data):
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            info = archive.getinfo('word/document.xml')
            if info.file_size > MAX_DOCX_XML_BYTES:
                raise CvFileError('This Word file is too large to read. Paste the text instead.')
            root = ElementTree.fromstring(archive.read(info))
    except CvFileError:
        raise
    except (zipfile.BadZipFile, KeyError, ElementTree.ParseError) as error:
        raise CvFileError('This Word file could not be read. Paste the text instead.') from error

    paragraphs = []
    for paragraph in root.iter(f'{WORD_NAMESPACE}p'):
        parts = []
        for node in paragraph.iter():
            if node.tag == f'{WORD_NAMESPACE}t' and node.text:
                parts.append(node.text)
            elif node.tag == f'{WORD_NAMESPACE}tab':
                parts.append(' ')
        paragraphs.append(''.join(parts))
    return '\n'.join(paragraphs)


def _tidy(text):
    lines = [' '.join(line.split()) for line in text.splitlines()]
    return re.sub(r'\n{3,}', '\n\n', '\n'.join(lines)).strip()


def extract_cv_text(uploaded_file):
    """Return the text of an uploaded CV, or raise CvFileError explaining what to do instead."""
    if uploaded_file.size > MAX_FILE_BYTES:
        raise CvFileError('This file is larger than 2 MB. Save a smaller copy, or paste the text instead.')
    data = uploaded_file.read()
    # Check the content, not the file name: a renamed file is still what its content says.
    if data.startswith(b'%PDF'):
        text = _pdf_text(data)
    elif data.startswith(b'PK\x03\x04'):
        text = _docx_text(data)
    else:
        raise CvFileError('Upload a PDF or Word (.docx) file, or paste the text instead.')

    text = _tidy(text)
    if not text:
        raise CvFileError(
            'No text was found in this file. It may be a scanned image. Paste the text instead.'
        )
    return text
