from django.conf import settings
from django.contrib.auth import login
from django.http import Http404
from django.shortcuts import redirect
from django.urls import reverse_lazy
from django.views.decorators.http import require_POST
from django.views.generic import CreateView

from .demo import get_demo_user

from .forms import RegistrationForm


class SignUpView(CreateView):
    form_class = RegistrationForm
    template_name = 'registration/signup.html'
    success_url = reverse_lazy('login')


@require_POST
def demo_login(request):
    """Log in to the shared demo account. Only available when DJANGO_DEMO_MODE is on."""
    if not settings.DEMO_MODE:
        raise Http404
    login(request, get_demo_user(), backend='django.contrib.auth.backends.ModelBackend')
    return redirect('home')
