"""Export a user's applications as a CSV file that opens cleanly in Excel and Google Sheets."""

import csv
import io


COLUMNS = (
    ('company', 'Company'),
    ('role', 'Role'),
    ('status', 'Status'),
    ('date_applied', 'Date applied'),
    ('deadline_date', 'Deadline'),
    ('location', 'Location'),
    ('job_type', 'Job type'),
    ('company_website', 'Company website'),
    ('job_link', 'Job link'),
    ('notes', 'Notes'),
)

# A cell starting with one of these is run as a formula by spreadsheet programs, so a
# malicious value such as =HYPERLINK(...) in a job posting could act when the file is opened.
_FORMULA_STARTS = ('=', '+', '-', '@', '\t', '\r')


def _safe_cell(value):
    text = '' if value is None else str(value)
    return f"'{text}" if text.startswith(_FORMULA_STARTS) else text


def applications_csv(applications):
    """Return the CSV text, with a byte order mark so Excel reads it as UTF-8."""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow([label for _field, label in COLUMNS])
    for application in applications:
        writer.writerow([_safe_cell(application.get(field)) for field, _label in COLUMNS])
    return '﻿' + buffer.getvalue()
