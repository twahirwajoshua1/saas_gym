from django.urls import path

from apps.accounts import views

app_name = "accounts"

urlpatterns = [
    path("login/", views.login_view, name="login"),
    path("logout/", views.logout_view, name="logout"),
    path("home/", views.home, name="home"),
    path("password/", views.password_change, name="password_change"),
    path("password/forgot/", views.forgot_password, name="forgot_password"),
    path("sign-in/code/", views.sign_in_code, name="sign_in_code"),
    path("sign-in/code/setup/", views.code_setup, name="code_setup"),
    path("password/reset/<str:uid>/<str:token>/", views.reset_password, name="reset_password"),
]
