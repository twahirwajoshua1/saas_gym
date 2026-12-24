"""Login screens. They collect input, call a service and show the result."""

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login, logout, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods, require_POST

from apps.accounts import services
from apps.accounts.forms import (
    ForgotPasswordForm,
    LoginForm,
    NewPasswordForm,
    PasswordChangeForm,
)
from apps.people import email as people_email


def login_view(request):
    """Show the sign-in form and sign the person in when it is submitted."""
    if request.user.is_authenticated:
        return redirect(settings.LOGIN_REDIRECT_URL)

    form = LoginForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        demo = services.demo_login(form.cleaned_data["username"], form.cleaned_data["password"])
        if demo is not None:
            if demo.user is None:
                return redirect(demo.url)  # a member: their card page, no login
            login(request, demo.user, backend=settings.AUTHENTICATION_BACKENDS[0])
            return redirect(settings.LOGIN_REDIRECT_URL)
        try:
            user = services.authenticate_by_identifier(
                request,
                identifier=form.cleaned_data["username"],
                password=form.cleaned_data["password"],
            )
        except services.TooManyAttempts as locked:
            # Says the same for every name, so it cannot show who has an account.
            form.add_error(
                None,
                "Too many wrong passwords, so sign-in for this name is locked for about "
                f"{locked.minutes_left} more minute(s). To sign in sooner, contact the "
                "platform administrator.",
            )
        else:
            if user is not None:
                login(request, user)
                return redirect(settings.LOGIN_REDIRECT_URL)
            # One message for every failure, so nobody can use this page to
            # find out which usernames have accounts.
            form.add_error(None, "The username or password is not correct.")

    return render(request, "accounts/login.html", {"form": form})


@require_POST
def logout_view(request):
    logout(request)
    return redirect("accounts:login")


@login_required
def home(request):
    """A simple page showing who is signed in."""
    return render(request, "accounts/home.html", {"person": request.user.person})


@login_required
def password_change(request):
    """Choose a new password. Required after a temporary password was given."""
    form = PasswordChangeForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            services.change_own_password(
                user=request.user,
                current_password=form.cleaned_data["current_password"],
                new_password=form.cleaned_data["new_password"],
            )
        except services.WrongPassword:
            form.add_error("current_password", "This is not your current password.")
        except ValidationError as error:
            form.add_error("new_password", error)
        else:
            update_session_auth_hash(request, request.user)  # stay signed in
            messages.success(request, "Your password was changed.")
            return redirect(settings.LOGIN_REDIRECT_URL)
    return render(
        request,
        "accounts/password_change.html",
        {"form": form, "required": request.user.must_change_password},
    )


@require_http_methods(["GET", "POST"])
def forgot_password(request):
    """Ask for a reset link by email. The answer is the same for any address."""
    form = ForgotPasswordForm(request.POST or None)
    asked = False
    if request.method == "POST" and form.is_valid():
        services.send_reset_links(
            form.cleaned_data["email"],
            lambda uid, token: request.build_absolute_uri(
                reverse("accounts:reset_password", args=[uid, token])
            ),
        )
        asked = True
    return render(
        request,
        "accounts/forgot_password.html",
        {"form": form, "asked": asked, "email_on": people_email.is_set_up()},
    )


@require_http_methods(["GET", "POST"])
def reset_password(request, uid, token):
    """The link from the email: choose a new password."""
    if services.user_for_reset_link(uid, token) is None:
        return render(request, "accounts/reset_password.html", {"broken": True})
    form = NewPasswordForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            user = services.reset_with_link(
                uid=uid, token=token, new_password=form.cleaned_data["new_password"]
            )
        except ValidationError as problem:
            form.add_error("new_password", problem)
        else:
            if user is None:
                return render(request, "accounts/reset_password.html", {"broken": True})
            messages.success(request, "Your password is changed. Sign in with the new one.")
            return redirect("accounts:login")
    return render(request, "accounts/reset_password.html", {"form": form})
