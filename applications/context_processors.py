from django.utils import timezone


def today(request):
    """Today's date in the app's time zone, so the browser never has to guess it."""
    return {'today_iso': timezone.localdate().isoformat()}
