import logging
from datetime import datetime, timezone

from bson import ObjectId
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ImproperlyConfigured
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_GET
from django.utils import timezone as django_timezone
from pymongo.errors import PyMongoError, ServerSelectionTimeoutError
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.models import owner_key_for

from .ai_service import AnalysisProviderError, analyze_job_description, match_cv
from .autofill import AutofillError, autofill_from_text, autofill_from_url
from .cv import MAX_CV_CHARACTERS, delete_cv, fingerprint, get_cv, save_cv, verified_match
from .cv_files import CvFileError, extract_cv_text
from .domains import InvalidDomain, normalize_domain
from .export import applications_csv
from .logos import find_logo
from .forms import ApplicationForm
from .history import initial_history, progress_stats, status_change_push, timeline, weekly_activity
from .mongo import get_application_collection
from .serializers import (
    APPLICATION_STATUSES,
    ApplicationSerializer,
    ApplicationStatusSerializer,
    AutofillRequestSerializer,
    JobDescriptionSerializer,
)


logger = logging.getLogger(__name__)

DATABASE_ERRORS = (ImproperlyConfigured, ServerSelectionTimeoutError, PyMongoError)


def _database_error_response(error):
    logger.error('MongoDB operation failed: %s', error)
    return Response(
        {'detail': 'The application database is unavailable. Check your MongoDB configuration and try again.'},
        status=status.HTTP_503_SERVICE_UNAVAILABLE,
    )


def _database_error_page(request, error):
    logger.error('MongoDB operation failed: %s', error)
    return render(
        request,
        'applications/database_error.html',
        status=status.HTTP_503_SERVICE_UNAVAILABLE,
    )


def _owned_application(collection, application_id, user):
    if not ObjectId.is_valid(application_id):
        return None
    return collection.find_one({'_id': ObjectId(application_id), 'owner_id': owner_key_for(user)})


def _status_counts(collection, owner_id):
    return {
        application_status: collection.count_documents(
            {'owner_id': owner_id, 'status': application_status}
        )
        for application_status in APPLICATION_STATUSES
    }


DATE_FIELDS = ('date_applied', 'deadline_date')


def _dates_to_iso(data):
    """Store dates as ISO strings in MongoDB, and missing optional dates as None."""
    for field in DATE_FIELDS:
        if field in data:
            data[field] = data[field].isoformat() if data[field] else None
    return data


def _update_command(document, update):
    """$set the update, and record a status change in the application's history."""
    command = {'$set': update}
    push = status_change_push(document.get('status'), update.get('status'), update['updated_at'])
    if push:
        command['$push'] = push
    return command


def _mark_expired_deadlines(applications):
    today = django_timezone.localdate().isoformat()
    for application in applications:
        deadline = application.get('deadline_date')
        # A passed deadline no longer matters once the application has been rejected.
        application['deadline_expired'] = bool(
            deadline and deadline < today and application.get('status') != 'Rejected'
        )


def dashboard_page(request):
    context = {}
    if request.user.is_authenticated:
        try:
            collection = get_application_collection()
            owner_id = owner_key_for(request.user)
            context['status_counts'] = _status_counts(collection, owner_id)
            context['total_applications'] = sum(context['status_counts'].values())
            recent = list(
                collection.find({'owner_id': owner_id}).sort('date_applied', -1).limit(5)
            )
            for application in recent:
                application['id'] = str(application['_id'])
            _mark_expired_deadlines(recent)
            context['recent_applications'] = recent
            everything = list(collection.find(
                {'owner_id': owner_id},
                {'status': 1, 'date_applied': 1, 'status_history': 1},
            ))
            today = django_timezone.localdate()
            context['stats'] = progress_stats(everything, today)
            context['activity'] = weekly_activity(everything, today)
            context['return_to'] = 'board'
            context['add_form'] = ApplicationForm()
        except DATABASE_ERRORS as error:
            return _database_error_page(request, error)
    return render(request, 'home.html', context)


@login_required
def application_list_page(request):
    try:
        collection = get_application_collection()
        owner_id = owner_key_for(request.user)
        applications = list(collection.find({'owner_id': owner_id}).sort('date_applied', -1))
        status_counts = _status_counts(collection, owner_id)
    except DATABASE_ERRORS as error:
        return _database_error_page(request, error)
    for application in applications:
        application['id'] = str(application['_id'])
    _mark_expired_deadlines(applications)
    return render(
        request,
        'applications/list.html',
        {
            'applications': applications,
            'statuses': APPLICATION_STATUSES,
            'status_counts': status_counts,
            'total_applications': len(applications),
            'return_to': 'list',
            'add_form': ApplicationForm(),
        },
    )


@login_required
def kanban_board_page(request):
    try:
        collection = get_application_collection()
        owner_id = owner_key_for(request.user)
        status_counts = _status_counts(collection, owner_id)
        total_applications = sum(status_counts.values())
    except DATABASE_ERRORS as error:
        return _database_error_page(request, error)
    return render(
        request,
        'applications/board.html',
        {
            'statuses': APPLICATION_STATUSES,
            'status_counts': status_counts,
            'total_applications': total_applications,
            'return_to': 'board',
            'add_form': ApplicationForm(),
        },
    )


@login_required
def application_create_page(request):
    form = ApplicationForm(request.POST if request.method == 'POST' else None)
    if request.method == 'POST' and form.is_valid():
        now = datetime.now(timezone.utc)
        document = {
            **_dates_to_iso(dict(form.cleaned_data)),
            'owner_id': owner_key_for(request.user),
            'status_history': initial_history(form.cleaned_data['status'], now),
            'created_at': now,
            'updated_at': now,
        }
        try:
            get_application_collection().insert_one(document)
        except DATABASE_ERRORS as error:
            return _database_error_page(request, error)
        if request.POST.get('return_to') == 'board':
            return redirect('kanban-board')
        return redirect('application-list-page')
    return render(
        request,
        'applications/form.html',
        {'form': form, 'page_title': 'Add application'},
    )


@login_required
def application_edit_page(request, application_id):
    try:
        collection = get_application_collection()
        document = _owned_application(collection, application_id, request.user)
    except DATABASE_ERRORS as error:
        return _database_error_page(request, error)
    if document is None:
        return render(request, 'applications/not_found.html', status=status.HTTP_404_NOT_FOUND)

    form = ApplicationForm(request.POST if request.method == 'POST' else None, initial=document)
    if request.method == 'POST' and form.is_valid():
        updated_at = datetime.now(timezone.utc)
        update = {**_dates_to_iso(dict(form.cleaned_data)), 'updated_at': updated_at}
        if form.cleaned_data['job_description'] != document.get('job_description', ''):
            update['ai_analysis'] = None
            update['cv_match'] = None
        try:
            collection.update_one(
                {'_id': document['_id'], 'owner_id': owner_key_for(request.user)},
                _update_command(document, update),
            )
        except DATABASE_ERRORS as error:
            return _database_error_page(request, error)
        return redirect('application-list-page')
    return render(
        request,
        'applications/form.html',
        {
            'form': form,
            'page_title': 'Edit application',
            'application_id': application_id,
            'analysis': document.get('ai_analysis'),
            'timeline': timeline(document),
            **_cv_match_context(request.user, document),
        },
    )


def _cv_match_context(user, document):
    try:
        cv = get_cv(owner_key_for(user))
    except DATABASE_ERRORS:
        cv = None
    match = document.get('cv_match')
    return {
        'has_cv': cv is not None,
        'cv_match': match,
        'cv_match_stale': bool(match and cv and match.get('cv_fingerprint') != fingerprint(cv['cv_text'])),
    }


@login_required
def application_delete_page(request, application_id):
    if request.method != 'POST':
        return redirect('application-list-page')
    try:
        collection = get_application_collection()
        document = _owned_application(collection, application_id, request.user)
        if document is not None:
            collection.delete_one({'_id': document['_id'], 'owner_id': owner_key_for(request.user)})
    except DATABASE_ERRORS as error:
        return _database_error_page(request, error)
    return redirect('application-list-page')


class ApplicationListCreateView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        try:
            documents = get_application_collection().find({'owner_id': owner_key_for(request.user)})
            return Response([ApplicationSerializer(document).data for document in documents])
        except (ImproperlyConfigured, ServerSelectionTimeoutError, PyMongoError) as error:
            return _database_error_response(error)

    def post(self, request):
        serializer = ApplicationSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        now = datetime.now(timezone.utc)
        document = {
            **serializer.validated_data,
            'owner_id': owner_key_for(request.user),
            'status_history': initial_history(serializer.validated_data['status'], now),
            'created_at': now,
            'updated_at': now,
        }
        _dates_to_iso(document)

        try:
            result = get_application_collection().insert_one(document)
            document['_id'] = result.inserted_id
            return Response(ApplicationSerializer(document).data, status=status.HTTP_201_CREATED)
        except (ImproperlyConfigured, ServerSelectionTimeoutError, PyMongoError) as error:
            return _database_error_response(error)


class ApplicationDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, application_id):
        try:
            collection = get_application_collection()
            document = _owned_application(collection, application_id, request.user)
        except (ImproperlyConfigured, ServerSelectionTimeoutError, PyMongoError) as error:
            return _database_error_response(error)
        if document is None:
            return Response({'detail': 'Application not found.'}, status=status.HTTP_404_NOT_FOUND)
        return Response(ApplicationSerializer(document).data)

    def put(self, request, application_id):
        try:
            collection = get_application_collection()
            document = _owned_application(collection, application_id, request.user)
        except (ImproperlyConfigured, ServerSelectionTimeoutError, PyMongoError) as error:
            return _database_error_response(error)
        if document is None:
            return Response({'detail': 'Application not found.'}, status=status.HTTP_404_NOT_FOUND)

        serializer = ApplicationSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        updated_at = datetime.now(timezone.utc)
        update = {**serializer.validated_data, 'updated_at': updated_at}
        _dates_to_iso(update)
        if serializer.validated_data['job_description'] != document.get('job_description', ''):
            update['ai_analysis'] = None
            update['cv_match'] = None
        try:
            collection.update_one(
                {'_id': document['_id'], 'owner_id': owner_key_for(request.user)},
                _update_command(document, update),
            )
        except (ImproperlyConfigured, ServerSelectionTimeoutError, PyMongoError) as error:
            return _database_error_response(error)
        document.update(update)
        return Response(ApplicationSerializer(document).data)

    def delete(self, request, application_id):
        try:
            collection = get_application_collection()
            document = _owned_application(collection, application_id, request.user)
            if document is None:
                return Response({'detail': 'Application not found.'}, status=status.HTTP_404_NOT_FOUND)
            collection.delete_one({'_id': document['_id'], 'owner_id': owner_key_for(request.user)})
        except (ImproperlyConfigured, ServerSelectionTimeoutError, PyMongoError) as error:
            return _database_error_response(error)
        return Response(status=status.HTTP_204_NO_CONTENT)


class ApplicationStatusUpdateView(APIView):
    permission_classes = [IsAuthenticated]

    def patch(self, request, application_id):
        serializer = ApplicationStatusSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        try:
            collection = get_application_collection()
            document = _owned_application(collection, application_id, request.user)
            if document is None:
                return Response({'detail': 'Application not found.'}, status=status.HTTP_404_NOT_FOUND)
            updated_at = datetime.now(timezone.utc)
            update = {'status': serializer.validated_data['status'], 'updated_at': updated_at}
            collection.update_one(
                {'_id': document['_id'], 'owner_id': owner_key_for(request.user)},
                _update_command(document, update),
            )
        except (ImproperlyConfigured, ServerSelectionTimeoutError, PyMongoError) as error:
            return _database_error_response(error)

        document.update(update)
        return Response(ApplicationSerializer(document).data)


class ApplicationAnalyzeView(APIView):
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'analysis'

    def post(self, request, application_id):
        description_serializer = JobDescriptionSerializer(data=request.data)
        if not description_serializer.is_valid():
            return Response(description_serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        try:
            collection = get_application_collection()
            document = _owned_application(collection, application_id, request.user)
        except DATABASE_ERRORS as error:
            return _database_error_response(error)
        if document is None:
            return Response({'detail': 'Application not found.'}, status=status.HTTP_404_NOT_FOUND)

        try:
            analysis = analyze_job_description(description_serializer.validated_data['job_description'])
        except ImproperlyConfigured as error:
            logger.error('AI analysis configuration error: %s', error)
            return Response(
                {'detail': str(error)},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        except AnalysisProviderError as error:
            return Response({'detail': str(error)}, status=status.HTTP_502_BAD_GATEWAY)

        updated_at = datetime.now(timezone.utc)
        update = {
            'job_description': description_serializer.validated_data['job_description'],
            # Record which model produced the analysis and when, so it is never mistaken
            # for the user's own notes.
            'ai_analysis': {'model': settings.GEMINI_MODEL, **analysis, 'analyzed_at': updated_at},
            'updated_at': updated_at,
        }
        try:
            collection.update_one(
                {'_id': document['_id'], 'owner_id': owner_key_for(request.user)},
                {'$set': update},
            )
        except DATABASE_ERRORS as error:
            return _database_error_response(error)

        return Response(update, status=status.HTTP_200_OK)



class ApplicationAutofillView(APIView):
    """Read a job posting and return form values for the user to review. Saves nothing."""

    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'autofill'

    def post(self, request):
        serializer = AutofillRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        job_link = serializer.validated_data.get('job_link')
        try:
            if job_link:
                result = autofill_from_url(job_link, today=django_timezone.localdate())
            else:
                result = autofill_from_text(
                    serializer.validated_data['job_text'], today=django_timezone.localdate()
                )
        except AutofillError as error:
            return Response(
                {'detail': str(error), 'suggest_paste': error.suggest_paste},
                status=error.status_code,
            )
        except ImproperlyConfigured as error:
            logger.error('Autofill configuration error: %s', error)
            return Response(
                {
                    'detail': 'This page has no readable job data, and AI reading is not set up. '
                              'Fill the form in yourself.',
                    'suggest_paste': False,
                },
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        except AnalysisProviderError as error:
            return Response({'detail': str(error), 'suggest_paste': False}, status=status.HTTP_502_BAD_GATEWAY)
        return Response(result)


@require_GET
@login_required
def company_logo(request, domain):
    """Serve the logo for a company website saved on one of the user's applications.

    Only domains the user has saved are looked up, so this cannot be used to make the
    server fetch arbitrary sites. A 404 tells the page to keep showing the letter instead.
    """
    try:
        domain = normalize_domain(domain)
    except InvalidDomain:
        raise Http404
    if not domain:
        raise Http404
    try:
        saved = get_application_collection().count_documents(
            {'owner_id': owner_key_for(request.user), 'company_website': domain}, limit=1,
        )
    except DATABASE_ERRORS as error:
        logger.error('MongoDB operation failed: %s', error)
        return HttpResponse(status=status.HTTP_503_SERVICE_UNAVAILABLE)
    if not saved:
        raise Http404

    logo = find_logo(domain)
    if logo is None:
        response = HttpResponse(status=404)
        response['Cache-Control'] = 'private, max-age=86400'
        return response
    content_type, image = logo
    response = HttpResponse(image, content_type=content_type)
    response['Cache-Control'] = 'private, max-age=604800'
    response['X-Content-Type-Options'] = 'nosniff'
    response['Content-Security-Policy'] = "default-src 'none'"
    return response


@require_GET
@login_required
def application_export_csv(request):
    """Download all of the user's applications as a CSV file."""
    try:
        applications = list(
            get_application_collection()
            .find({'owner_id': owner_key_for(request.user)})
            .sort('date_applied', -1)
        )
    except DATABASE_ERRORS as error:
        return _database_error_page(request, error)
    filename = f'applications-{django_timezone.localdate().isoformat()}.csv'
    response = HttpResponse(applications_csv(applications), content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response


def _is_demo_user(user):
    return settings.DEMO_MODE and user.username == settings.DEMO_USERNAME


@login_required
def cv_page(request):
    """View, replace, or delete the user's CV. An uploaded file only fills in the text to check."""
    owner_id = owner_key_for(request.user)
    read_only = _is_demo_user(request.user)
    error = ''
    draft = None  # Text to show instead of the saved CV: an upload to review, or a rejected save.
    if request.method == 'POST':
        if read_only:
            messages.info(request, 'The demo account uses a fixed sample CV, so it cannot be changed.')
            return redirect('cv-page')
        action = request.POST.get('action')
        try:
            if action == 'delete':
                delete_cv(owner_id)
                messages.success(request, 'Your CV and every comparison made from it were deleted.')
                return redirect('cv-page')
            if action == 'upload':
                uploaded = request.FILES.get('cv_file')
                if uploaded is None:
                    error = 'Choose a PDF or Word file first.'
                else:
                    try:
                        draft = extract_cv_text(uploaded)
                        messages.info(request, 'Text read from your file. Check it below and fix anything that looks wrong, then click Save CV.')
                    except CvFileError as file_error:
                        error = str(file_error)
            else:
                cv_text = request.POST.get('cv_text', '').strip()
                if not cv_text:
                    error = 'Paste your CV text before saving.'
                elif len(cv_text) > MAX_CV_CHARACTERS:
                    error = f'Your CV is too long. Keep it under {MAX_CV_CHARACTERS:,} characters.'
                else:
                    save_cv(owner_id, cv_text)
                    messages.success(request, 'Your CV was saved. Open an application to compare it.')
                    return redirect('cv-page')
                if error:
                    draft = request.POST.get('cv_text', '')
        except DATABASE_ERRORS as database_error:
            return _database_error_page(request, database_error)
    try:
        cv = get_cv(owner_id)
    except DATABASE_ERRORS as database_error:
        return _database_error_page(request, database_error)
    return render(request, 'applications/cv.html', {
        'cv': cv,
        'cv_text': draft if draft is not None else (cv or {}).get('cv_text', ''),
        'error': error,
        'read_only': read_only,
        'max_characters': MAX_CV_CHARACTERS,
    })


class ApplicationCvMatchView(APIView):
    """Compare the user's CV with one application's job description, and save the result."""

    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'cv_match'

    def post(self, request, application_id):
        owner_id = owner_key_for(request.user)
        try:
            collection = get_application_collection()
            document = _owned_application(collection, application_id, request.user)
            cv = get_cv(owner_id)
        except DATABASE_ERRORS as error:
            return _database_error_response(error)
        if document is None:
            return Response({'detail': 'Application not found.'}, status=status.HTTP_404_NOT_FOUND)
        if cv is None:
            return Response({'detail': 'Add your CV first, on the Your CV page.'}, status=status.HTTP_400_BAD_REQUEST)
        job_description = (document.get('job_description') or '').strip()
        if not job_description:
            return Response(
                {'detail': 'Add the job description to this application first, then save it.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            result = verified_match(cv['cv_text'], match_cv(cv['cv_text'], job_description))
        except ImproperlyConfigured as error:
            logger.error('CV match configuration error: %s', error)
            return Response({'detail': str(error)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        except AnalysisProviderError as error:
            return Response({'detail': str(error)}, status=status.HTTP_502_BAD_GATEWAY)

        cv_match = {
            **result,
            'cv_fingerprint': fingerprint(cv['cv_text']),
            'matched_at': datetime.now(timezone.utc),
        }
        try:
            collection.update_one(
                {'_id': document['_id'], 'owner_id': owner_id}, {'$set': {'cv_match': cv_match}},
            )
        except DATABASE_ERRORS as error:
            return _database_error_response(error)
        return Response({'cv_match': cv_match})
