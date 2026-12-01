from django.conf import settings


def demo(request):
    user = getattr(request, 'user', None)
    return {
        'demo_mode': settings.DEMO_MODE,
        'is_demo_user': bool(
            settings.DEMO_MODE and user and user.is_authenticated and user.username == settings.DEMO_USERNAME
        ),
    }
