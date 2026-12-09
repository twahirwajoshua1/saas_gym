"""
How a username (or email) and password are checked.

Django asks an "authentication backend" whether a sign-in is correct. This one
is Django's own idea, with three additions:

  * what the person types may be a username or, for company officers, an email;
    capital letters and spaces around it do not matter;
  * wrong attempts are counted and the name is locked after too many;
  * every wrong attempt and every lock is written to the sign-in log.

Every sign-in goes through here: our own sign-in page and the platform admin's.
"""

from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend
from django.core.exceptions import PermissionDenied

from apps.accounts import signins, throttle
from apps.accounts.models import SignInEvent


def find_account(identifier: str):
    """The account whose username, or email, is this. None if there is none."""
    User = get_user_model()
    if "@" in identifier:
        return User.objects.filter(email=identifier).select_related("person").first()
    return User.objects.filter(username=identifier).select_related("person").first()


class ThrottledSignInBackend(ModelBackend):
    def authenticate(self, request, username=None, password=None, **kwargs):
        if username is None:
            username = kwargs.get(get_user_model().USERNAME_FIELD)
        if username is None or password is None:
            return None

        identifier = username.strip().lower()
        if not identifier:
            return None

        if throttle.locked_until(identifier):
            # Refuse without even looking at the password.
            signins.record(SignInEvent.Kind.BLOCKED, identifier=identifier, request=request)
            raise PermissionDenied("Sign-in for this name is temporarily locked.")

        account = find_account(identifier)
        if account is None:
            # Spend the same time as a real check, so speed does not show who exists.
            get_user_model()().set_password(password)
            user = None
        else:
            ok = account.check_password(password) and self.user_can_authenticate(account)
            user = account if ok else None

        if user is None:
            signins.record(
                SignInEvent.Kind.WRONG_PASSWORD,
                identifier=identifier,
                user=account,
                request=request,
            )
            if throttle.record_failure(identifier):
                signins.record(
                    SignInEvent.Kind.LOCKED, identifier=identifier, user=account, request=request
                )
        else:
            throttle.clear(identifier)
        return user
