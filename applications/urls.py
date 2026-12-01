from django.urls import path

from .views import (
    ApplicationAnalyzeView,
    ApplicationAutofillView,
    ApplicationCvMatchView,
    ApplicationDetailView,
    ApplicationListCreateView,
    ApplicationStatusUpdateView,
)

urlpatterns = [
    path('applications/', ApplicationListCreateView.as_view(), name='application-list'),
    # Must come before the <application_id> routes, or 'autofill' would be read as an ID.
    path('applications/autofill/', ApplicationAutofillView.as_view(), name='application-autofill'),
    path('applications/<str:application_id>/cv-match/', ApplicationCvMatchView.as_view(), name='application-cv-match'),
    path('applications/<str:application_id>/analyze/', ApplicationAnalyzeView.as_view(), name='application-analyze'),
    path('applications/<str:application_id>/status/', ApplicationStatusUpdateView.as_view(), name='application-status'),
    path('applications/<str:application_id>/', ApplicationDetailView.as_view(), name='application-detail'),
]
