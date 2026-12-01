import logging
import json

import httpx
from google import genai
from google.genai.errors import APIError
from google.genai.types import GenerateContentConfig, HttpOptions, HttpRetryOptions
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

from .serializers import JOB_TYPES, AnalysisResultSerializer


logger = logging.getLogger(__name__)


class AnalysisProviderError(Exception):
    pass


MIN_SUMMARY_WORDS = 20
MAX_SUMMARY_WORDS = 80


def summary_word_limit(job_description):
    """A summary must be much shorter than its source.

    Aim for a quarter of the description's length (20 to 80 words), and never allow more
    than half of it, so a short posting gets a short summary.
    """
    source_words = len(job_description.split())
    target = max(MIN_SUMMARY_WORDS, min(MAX_SUMMARY_WORDS, source_words // 4))
    return max(8, min(target, source_words // 2))


def _limit_words(text, limit):
    """Cut text to at most `limit` words, ending on a full sentence where possible."""
    words = text.split()
    if len(words) <= limit:
        return text.strip()
    shortened = ' '.join(words[:limit])
    if shortened[-1] in '.!?':
        return shortened
    sentence_end = max(shortened.rfind('. '), shortened.rfind('! '), shortened.rfind('? '))
    if sentence_end > 0:
        return shortened[:sentence_end + 1]
    return shortened.rstrip(',;:') + '…'


class _ProviderBusy(AnalysisProviderError):
    """The provider is overloaded, rate limited, or too slow. Another provider may work."""


BUSY_MESSAGE = 'The AI service is busy right now. Try again in a minute.'


def _parse_json_object(content):
    if not content:
        raise AnalysisProviderError('The AI service returned an empty response.')
    content = content.strip()
    if content.startswith('```'):
        # Some models wrap JSON in a Markdown code fence despite being asked not to.
        content = content.strip('`').removeprefix('json').strip()
    try:
        result = json.loads(content)
    except json.JSONDecodeError as error:
        raise AnalysisProviderError('The AI service returned an invalid response.') from error
    if not isinstance(result, dict):
        raise AnalysisProviderError('The AI service returned an unexpected response format.')
    return result


def _call_gemini(model, prompt, system_instruction, response_schema, temperature):
    # The SDK's default is 5 attempts with growing waits and no time limit, which can leave
    # a user waiting for minutes. Make one attempt with a time limit, and let the provider
    # chain move on to the next model instead.
    client = genai.Client(
        api_key=settings.GEMINI_API_KEY,
        http_options=HttpOptions(
            timeout=settings.AI_TIMEOUT_SECONDS * 1000,
            retry_options=HttpRetryOptions(attempts=1),
        ),
    )
    try:
        response = client.models.generate_content(
            model=model,
            contents=prompt,
            config=GenerateContentConfig(
                system_instruction=system_instruction,
                response_mime_type='application/json',
                response_schema=response_schema,
                temperature=temperature,
            ),
        )
    except APIError as error:
        if getattr(error, 'code', None) in (429, 500, 503, 504):
            raise _ProviderBusy(BUSY_MESSAGE) from error
        logger.exception('Gemini request to %s failed.', model)
        raise AnalysisProviderError('The AI service could not complete the request.') from error
    except (httpx.TimeoutException, httpx.TransportError) as error:
        raise _ProviderBusy(BUSY_MESSAGE) from error
    return _parse_json_object(response.text)


def _call_openai_compatible(prompt, system_instruction, response_schema, temperature):
    """Call a provider that uses the OpenAI chat completions format (Groq, OpenRouter, and others)."""
    url = settings.AI_FALLBACK_BASE_URL.rstrip('/') + '/chat/completions'
    instruction = (
        f'{system_instruction}\n\nRespond with only a JSON object, with no other text, '
        f'that matches this JSON Schema:\n{json.dumps(response_schema)}'
    )
    try:
        response = httpx.post(
            url,
            headers={'Authorization': f'Bearer {settings.AI_FALLBACK_API_KEY}'},
            json={
                'model': settings.AI_FALLBACK_MODEL,
                'messages': [
                    {'role': 'system', 'content': instruction},
                    {'role': 'user', 'content': prompt},
                ],
                'temperature': temperature,
                'response_format': {'type': 'json_object'},
            },
            timeout=settings.AI_TIMEOUT_SECONDS,
        )
    except (httpx.TimeoutException, httpx.TransportError) as error:
        raise _ProviderBusy(BUSY_MESSAGE) from error
    if response.status_code in (429, 500, 502, 503, 504):
        raise _ProviderBusy(BUSY_MESSAGE)
    if response.status_code != 200:
        logger.error('Fallback AI provider returned HTTP %s.', response.status_code)
        raise AnalysisProviderError('The AI service could not complete the request.')
    try:
        content = response.json()['choices'][0]['message']['content']
    except (ValueError, KeyError, IndexError, TypeError) as error:
        raise AnalysisProviderError('The AI service returned an unexpected response format.') from error
    return _parse_json_object(content)


def _providers():
    """The configured providers, in the order they are tried, as (label, call) pairs."""
    providers = []
    if settings.GEMINI_API_KEY:
        models = [settings.GEMINI_MODEL]
        if settings.GEMINI_FALLBACK_MODEL and settings.GEMINI_FALLBACK_MODEL != settings.GEMINI_MODEL:
            models.append(settings.GEMINI_FALLBACK_MODEL)
        for model in models:
            providers.append((model, lambda *args, model=model: _call_gemini(model, *args)))
    if settings.AI_FALLBACK_BASE_URL and settings.AI_FALLBACK_API_KEY and settings.AI_FALLBACK_MODEL:
        providers.append((settings.AI_FALLBACK_MODEL, _call_openai_compatible))
    return providers


def _generate_json(prompt, system_instruction, response_schema, temperature):
    """Make one structured AI request and return (parsed JSON object, model name).

    Providers are tried in order: the main Gemini model, the fallback Gemini model, then
    the optional OpenAI-compatible provider. The next one is tried when a provider fails.
    """
    providers = _providers()
    if not providers:
        raise ImproperlyConfigured(
            'Set GEMINI_API_KEY (or the AI_FALLBACK_* settings) in your .env file to use AI features.'
        )

    last_error = None
    for label, call in providers:
        try:
            return call(prompt, system_instruction, response_schema, temperature), label
        except AnalysisProviderError as error:
            logger.warning('AI provider %s failed (%s); trying the next one if configured.', label, error)
            last_error = error
    raise last_error


def analyze_job_description(job_description):
    word_limit = summary_word_limit(job_description)
    response_schema = {
        'type': 'object',
        'properties': {
            'summary': {'type': 'string'},
            'required_skills': {'type': 'array', 'items': {'type': 'string'}},
            'skills_to_highlight': {'type': 'array', 'items': {'type': 'string'}},
            'things_to_note': {'type': 'array', 'items': {'type': 'string'}},
        },
        'required': ['summary', 'required_skills', 'skills_to_highlight', 'things_to_note'],
    }
    system_instruction = (
        'You help a job seeker understand a job description quickly.\n'
        f'- summary: at most {word_limit} words, 1 to 3 sentences. Say what the role is, its level, '
        'and what the person would mainly do. Do not restate the description or list skills here.\n'
        '- required_skills: up to 12 skills or qualifications the description requires, each a short phrase.\n'
        '- skills_to_highlight: up to 8 skills the description emphasizes most, which a candidate '
        'should lead with if their experience supports them.\n'
        '- things_to_note: up to 5 observations a careful reader would point out, each under 20 words. '
        'For example: salary not stated, on-call or travel duties, visa or location requirements, '
        'a title that does not match the experience asked for, or vague responsibilities. '
        'Only include what the description states or clearly leaves out. Return an empty list if '
        'nothing stands out.\n'
        'Use only the supplied text. Do not invent facts about the employer or the candidate.'
    )
    result, model = _generate_json(
        f'Analyze this job description:\n\n{job_description}',
        system_instruction,
        response_schema,
        temperature=0.2,
    )

    serializer = AnalysisResultSerializer(data=result)
    if not serializer.is_valid():
        raise AnalysisProviderError('The AI analysis service returned an unexpected response format.')
    analysis = dict(serializer.validated_data)
    # Enforce the length limit here as well: the model does not always follow it.
    analysis['summary'] = _limit_words(analysis['summary'], word_limit)
    analysis['model'] = model
    return analysis


def extract_job_fields(text):
    """Ask the model where each job detail appears in `text`.

    The model is told to copy values exactly. The caller must still check every value
    against the text before using it (see applications.autofill).
    """
    response_schema = {
        'type': 'object',
        'properties': {
            'company': {'type': 'string'},
            'company_website': {'type': 'string'},
            'role': {'type': 'string'},
            'location': {'type': 'string'},
            # Gemini rejects an empty enum value, so "Not stated" stands for no job type.
            'job_type': {'type': 'string', 'enum': ['Not stated', *JOB_TYPES]},
            'deadline_text': {'type': 'string'},
            'deadline_date': {'type': 'string'},
            'description_first_words': {'type': 'string'},
            'description_last_words': {'type': 'string'},
        },
        'required': [
            'company', 'company_website', 'role', 'location', 'job_type', 'deadline_text', 'deadline_date',
            'description_first_words', 'description_last_words',
        ],
    }
    system_instruction = (
        'Extract details of the single job posting in the supplied text. Accuracy matters more '
        'than completeness: return an empty string for anything the text does not clearly state.\n'
        '- company: the hiring company name, copied exactly as written in the text.\n'
        '- company_website: the hiring company\'s own website address, copied exactly, only if the '
        'text states it. Not the job site or application portal.\n'
        '- role: the job title, copied exactly as written in the text.\n'
        '- location: the work location copied exactly as written (city, region, country, or "Remote").\n'
        '- job_type: one of the allowed values if the text states the employment type, '
        'otherwise "Not stated".\n'
        '- deadline_text: the exact words stating an application closing date, only if the text '
        'gives a specific date. Not posting dates, not start dates, not "rolling" or "as soon as possible".\n'
        '- deadline_date: that closing date as YYYY-MM-DD, or an empty string.\n'
        '- description_first_words: the first 8 to 12 words of the job description section, copied '
        'exactly. The description section covers the role overview, responsibilities and requirements; '
        'it excludes site navigation, cookie notices, and lists of other jobs.\n'
        '- description_last_words: the last 8 to 12 words of that section, copied exactly.\n'
        'Never paraphrase, translate, or correct spelling. Never guess.'
    )
    result, _model = _generate_json(
        f'Text of a job posting:\n\n{text}',
        system_instruction,
        response_schema,
        temperature=0,
    )
    return result


CV_FIT_SUMMARY_WORDS = 45


def match_cv(cv_text, job_description):
    """Compare a CV with a job description.

    Returns {fit_summary, matched: [{requirement, evidence}], missing: [requirement], model}.
    Every `evidence` must be an exact quote from the CV; the caller drops any it cannot find.
    """
    response_schema = {
        'type': 'object',
        'properties': {
            'fit_summary': {'type': 'string'},
            'matched': {
                'type': 'array',
                'items': {
                    'type': 'object',
                    'properties': {
                        'requirement': {'type': 'string'},
                        'evidence': {'type': 'string'},
                    },
                    'required': ['requirement', 'evidence'],
                },
            },
            'missing': {'type': 'array', 'items': {'type': 'string'}},
        },
        'required': ['fit_summary', 'matched', 'missing'],
    }
    system_instruction = (
        'You compare a candidate\'s CV with a job description, honestly and briefly.\n'
        f'- fit_summary: at most {CV_FIT_SUMMARY_WORDS} words. How well the CV fits the job\'s main '
        'requirements, and the biggest gap if there is one. Do not flatter.\n'
        '- matched: up to 10 requirements from the job description that the CV shows evidence for. '
        'requirement is a short phrase. evidence is an exact quote from the CV, at most 25 words, copied '
        'character for character, that shows it. If you cannot quote the CV, leave the requirement out.\n'
        '- missing: up to 8 important requirements from the job description that the CV does not show.\n'
        'Use only the two texts. Never invent or assume experience that the CV does not state.'
    )
    result, model = _generate_json(
        f'CV:\n\n{cv_text}\n\n---\n\nJob description:\n\n{job_description}',
        system_instruction,
        response_schema,
        temperature=0.1,
    )
    if not isinstance(result.get('fit_summary'), str):
        raise AnalysisProviderError('The AI service returned an unexpected response format.')
    matched = [
        {'requirement': str(item.get('requirement', ''))[:120], 'evidence': str(item.get('evidence', ''))[:300]}
        for item in result.get('matched') or []
        if isinstance(item, dict) and item.get('requirement') and item.get('evidence')
    ][:10]
    missing = [str(item)[:120] for item in result.get('missing') or [] if isinstance(item, str) and item][:8]
    return {
        'fit_summary': _limit_words(result['fit_summary'], CV_FIT_SUMMARY_WORDS),
        'matched': matched,
        'missing': missing,
        'model': model,
    }
