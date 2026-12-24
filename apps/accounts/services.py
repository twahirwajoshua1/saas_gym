"""Business rules for login accounts."""

import math
import secrets

from django.conf import settings
from django.contrib.auth import authenticate
from django.contrib.auth.hashers import check_password, make_password
from django.contrib.auth.password_validation import validate_password
from django.contrib.auth.tokens import default_token_generator
from django.core.cache import cache
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.validators import validate_email
from django.db import models, transaction
from django.utils import timezone
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_decode, urlsafe_base64_encode

from apps.accounts import signins, throttle, usernames
from apps.accounts.models import DemoLogin, SignInEvent, User
from apps.audit import services as audit
from apps.people import email as people_email
from apps.people import services as people_services
from apps.people.models import Person


class AccountAlreadyExists(Exception):
    """This person already has a login account."""


class TooManyAttempts(Exception):
    """Sign-in for this username is locked after too many wrong passwords."""

    def __init__(self, locked_until):
        self.locked_until = locked_until
        super().__init__("Too many wrong attempts.")

    @property
    def minutes_left(self) -> int:
        seconds = (self.locked_until - timezone.now()).total_seconds()
        return max(1, math.ceil(seconds / 60))


# Letters and digits that cannot be mistaken for each other when read aloud
# or copied from a screen (no 0/o, 1/l/i).
_EASY_CHARACTERS = "abcdefghjkmnpqrstuvwxyz23456789"


def generate_temporary_password() -> str:
    """A random password that is easy to read out, for example "kp7m-x3ra-9wth"."""
    groups = ["".join(secrets.choice(_EASY_CHARACTERS) for _ in range(4)) for _ in range(3)]
    return "-".join(groups)


class UsernameProblem(Exception):
    """A username or email cannot be used. `reason` says why, in a few words."""

    def __init__(self, reason):
        self.reason = reason
        super().__init__(reason)


def clean_email(email: str) -> str:
    """The email as stored (lower case), or "" for none. Raises ValidationError if it is not one."""
    email = (email or "").strip().lower()
    if not email:
        return ""
    try:
        validate_email(email)
    except ValidationError:
        raise ValidationError("Enter a valid email address.") from None
    if User.objects.filter(email=email).exists():
        raise ValidationError("Another account already uses that email.")
    return email


@transaction.atomic
def create_user_account(
    *,
    person: Person,
    password: str,
    actor: Person | None = None,
    gym=None,
    temporary: bool = False,
    email: str = "",
    log=None,
) -> User:
    """
    Give a person a login account. The username is made from their name (see
    usernames.py). Company officers also get an email to sign in with.

    `gym` is the gym this happened in (for the audit log), if any. With
    `temporary=True` the person must choose a new password at their first sign-in.

    Raises AccountAlreadyExists, or Django's ValidationError if the password
    is too weak.
    """
    if User.objects.filter(person=person).exists():
        raise AccountAlreadyExists(f"{person} already has a login account.")

    validate_password(password)
    email = clean_email(email)
    user = User.objects.create_user(
        phone=person.phone,
        password=password,
        person=person,
        must_change_password=temporary,
        email=email,
    )
    summary = f"A login account was created for {person.full_name}"
    if log is not None:
        # The caller writes the entry its own way (a company's administrator
        # may add this one entry but not read the platform's log).
        log(user, summary)
    else:
        audit.record(
            action="account.created",
            summary=summary,
            gym=gym,
            actor=actor,
            target=user,
            details={"person": person.public_id},
        )
    signins.record(
        SignInEvent.Kind.ACCOUNT_CREATED,
        user=user,
        note=f"by {actor.full_name}" if actor else "",
    )
    return user


@transaction.atomic
def set_temporary_password(*, user: User, actor: Person, gym) -> str:
    """
    Give an account a new random password that must be changed at the next
    sign-in, and remove any sign-in lock. Returns the password, to be shown once.

    Who may do this is decided by the caller (see apps/team).
    """
    password = generate_temporary_password()
    user.set_password(password)
    user.must_change_password = True
    user.save(update_fields=["password", "must_change_password"])
    had_lock = throttle.clear(user.username)
    if user.email:
        had_lock = throttle.clear(user.email) or had_lock
    signins.record(SignInEvent.Kind.PASSWORD_RESET, user=user, note=f"by {actor.full_name}")
    if had_lock:
        signins.record(SignInEvent.Kind.UNLOCKED, user=user, note=f"by {actor.full_name}")
    audit.record(
        action="account.password_reset",
        summary=f"{actor.full_name} set a temporary password for {user.person.full_name}",
        gym=gym,
        actor=actor,
        target=user,
    )
    return password


class WrongPassword(Exception):
    """The current password given is not correct."""


@transaction.atomic
def change_own_password(*, user: User, current_password: str, new_password: str) -> None:
    """
    A person changes their own password. Raises WrongPassword, or Django's
    ValidationError if the new one is too weak.
    """
    if not user.check_password(current_password):
        raise WrongPassword()
    validate_password(new_password, user=user)
    user.set_password(new_password)
    user.must_change_password = False
    user.save(update_fields=["password", "must_change_password"])
    signins.record(SignInEvent.Kind.PASSWORD_CHANGED, user=user)


def authenticate_by_identifier(request, *, identifier: str, password: str) -> User | None:
    """
    Return the user if the username (or email) and password are correct, otherwise None.

    Raises TooManyAttempts if the name is locked (see throttle.py). The
    counting itself happens in backends.py, so that every way of signing in
    is covered.
    """
    key = (identifier or "").strip().lower()
    if not key:
        return None

    user = authenticate(request, username=key, password=password)
    if user is None:
        locked_until = throttle.locked_until(key)
        if locked_until:
            raise TooManyAttempts(locked_until)
    return user


@transaction.atomic
def unlock_sign_in(*, identifier: str, by: str = "") -> bool:
    """
    Remove a sign-in lock early (a platform action). Returns False if there was none.
    `by` is who did it, for the sign-in log.
    """
    key = (identifier or "").strip().lower()
    if not throttle.clear(key):
        return False
    found = User.objects.filter(models.Q(username=key) | models.Q(email=key)).first()
    signins.record(
        SignInEvent.Kind.UNLOCKED,
        identifier=key,
        user=found,
        note=f"by {by}" if by else "from the server",
    )
    audit.record(
        action="account.unlocked",
        summary="A sign-in lock was removed",
        details={"name": key},
    )
    return True


@transaction.atomic
def change_account_details(*, account: User, username: str, email: str, by: User) -> None:
    """
    The platform administrator changes someone's username or email.
    Raises UsernameProblem, or ValidationError for a bad email.
    """
    if not (by.is_staff and by.is_active):
        raise PermissionDenied("Only platform administrators may change these.")
    username = usernames.clean(username)
    if not usernames.is_valid(username):
        raise UsernameProblem("invalid")
    if User.objects.filter(username=username).exclude(pk=account.pk).exists():
        raise UsernameProblem("taken")
    new_email = (email or "").strip().lower()
    if new_email != account.email:
        if new_email:
            try:
                validate_email(new_email)
            except ValidationError:
                raise ValidationError("Enter a valid email address.") from None
            if User.objects.filter(email=new_email).exclude(pk=account.pk).exists():
                raise ValidationError("Another account already uses that email.")
    changes = []
    if username != account.username:
        changes.append(f"username {account.username} to {username}")
    if new_email != account.email:
        changes.append("email")
    if not changes:
        return
    old_username = account.username
    account.username, account.email = username, new_email
    account.save(update_fields=["username", "email"])
    signins.record(
        SignInEvent.Kind.ACCOUNT_CHANGED,
        identifier=old_username,
        user=account,
        note=f"{' and '.join(changes)} by {by.person.full_name}"[:200],
    )
    audit.record(
        action="account.changed",
        summary=f"{by.person.full_name} changed the sign-in details of {account.person.full_name}",
        actor=by.person,
        target=account,
    )


@transaction.atomic
def create_platform_admin(*, full_name: str, phone: str, password: str, username: str = "") -> User:
    """
    Create an account for someone who runs the platform itself.

    If the person is already registered, their existing record is used.
    """
    person = people_services.find_person_by_phone(phone)
    if person is None:
        person = people_services.create_person(full_name=full_name, phone=phone)

    if User.objects.filter(person=person).exists():
        raise AccountAlreadyExists(f"{person} already has a login account.")

    validate_password(password)
    username = usernames.clean(username)
    if username and (
        not usernames.is_valid(username) or User.objects.filter(username=username).exists()
    ):
        raise ValidationError("That username is not valid or is already taken.")
    user = User.objects.create_user(
        phone=person.phone,
        password=password,
        person=person,
        username=username or None,
        is_staff=True,
        is_superuser=True,
    )
    audit.record(
        action="platform_admin.created",
        summary=f"{person.full_name} was made a platform administrator",
        target=user,
        details={"person": person.public_id},
    )
    signins.record(SignInEvent.Kind.ACCOUNT_CREATED, user=user, note="platform administrator")
    return user


# --- Demo names (developer's computer only) -----------------------------------


def demo_names_on() -> bool:
    """
    Whether demo names work. Both switches, checked again here and not only
    in settings, so nothing that changes DEMO_LOGINS later can turn them on
    while DEBUG is off: a server holding real data never accepts them.
    """
    return bool(settings.DEMO_LOGINS and settings.DEBUG)


def demo_login(name: str, password: str) -> DemoLogin | None:
    """The demo shortcut for this name and password, or None. Off unless demo names are on."""
    if not demo_names_on():
        return None
    found = DemoLogin.objects.select_related("user").filter(name=(name or "").strip().lower())
    demo = found.first()
    if demo is None or not check_password(password, demo.password):
        return None
    if demo.user is not None and not demo.user.is_active:
        return None
    return demo


def set_demo_login(*, name: str, password: str, user=None, url: str = "", label: str = ""):
    """Create or replace a demo shortcut. Refuses unless demo names are on."""
    if not demo_names_on():
        raise RuntimeError("Demo names are off. They need DEBUG=True and DEMO_LOGINS=True.")
    DemoLogin.objects.update_or_create(
        name=name.strip().lower(),
        defaults={"password": make_password(password), "user": user, "url": url, "label": label},
    )


# --- Forgotten password: a reset link by email (decision 0053) -------------
#
# Only for gym staff with an email on their account. The platform team is left
# out on purpose: its accounts reach every gym, so a lost password there is
# reset by another platform administrator, never by an emailed link.

RESET_EMAILS_PER_HOUR = 3


def send_reset_links(address: str, link_for) -> bool:
    """
    Email a reset link to each staff account with this email. `link_for(uid, token)`
    makes the full web address. The page answers the same either way.
    """
    address = (address or "").strip().lower()
    key = "reset-email:" + address
    sent_lately = cache.get(key, 0)
    if not address or sent_lately >= RESET_EMAILS_PER_HOUR:
        return False
    sent = False
    for user in User.objects.filter(email__iexact=address, is_active=True, is_staff=False):
        if not user.has_usable_password():
            continue
        link = link_for(
            urlsafe_base64_encode(force_bytes(user.pk)), default_token_generator.make_token(user)
        )
        sent = (
            people_email.send(
                user.email,
                "Reset your password",
                f"Hello {user.person.full_name},\n\n"
                f"Someone asked to reset the password of the account '{user.username}'.\n"
                f"Open this link to choose a new one:\n{link}\n\n"
                "The link works once and only for a short time. If you did not ask, ignore "
                "this email: your password stays as it is.",
            )
            or sent
        )
    cache.set(key, sent_lately + 1, 3600)
    return sent


def user_for_reset_link(uid: str, token: str) -> User | None:
    """The account a reset link is for, or None if the link is wrong, used or too old."""
    try:
        pk = int(urlsafe_base64_decode(uid).decode())
    except (ValueError, TypeError, UnicodeDecodeError):
        return None
    user = User.objects.filter(pk=pk, is_active=True, is_staff=False).first()
    if user is None or not default_token_generator.check_token(user, token):
        return None
    return user


@transaction.atomic
def reset_with_link(*, uid: str, token: str, new_password: str) -> User | None:
    """
    Set a new password from an emailed link. None if the link no longer works;
    Django's ValidationError if the password is too weak. Removes any sign-in lock.
    """
    user = user_for_reset_link(uid, token)
    if user is None:
        return None
    validate_password(new_password, user=user)
    user.set_password(new_password)  # this also makes the link stop working
    user.must_change_password = False
    user.save(update_fields=["password", "must_change_password"])
    throttle.clear(user.username)
    if user.email:
        throttle.clear(user.email)
    signins.record(SignInEvent.Kind.PASSWORD_RESET, user=user, note="by an emailed link")
    return user


def active_user(pk) -> User | None:
    """An account that may still sign in, for the second sign-in step."""
    return User.objects.filter(pk=pk, is_active=True).first()
