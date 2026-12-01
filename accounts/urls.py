from django.contrib.auth import views as auth_views
from django.urls import path

from .forms import LoginForm
from .views import SignUpView, demo_login

urlpatterns = [
    path('signup/', SignUpView.as_view(), name='signup'),
    path('demo/', demo_login, name='demo-login'),
    path(
        'login/',
        auth_views.LoginView.as_view(
            template_name='registration/login.html',
            authentication_form=LoginForm,
        ),
        name='login',
    ),
    path('logout/', auth_views.LogoutView.as_view(), name='logout'),
]
