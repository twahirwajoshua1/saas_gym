from django.contrib.auth.models import AbstractBaseUser, BaseUserManager, PermissionsMixin
from django.db import models

from apps.people.models import Person
from apps.people.phones import normalize_phone


class UserManager(BaseUserManager):
    """Creates user accounts. Django calls this when it needs to make a user."""

    def create_user(self, phone, password=None, *, person, **extra_fields):
        user = self.model(phone=normalize_phone(phone), person=person, **extra_fields)
        # set_password stores a scrambled (hashed) version, never the password itself.
        user.set_password(password)
        user.save(using=self._db)
        return user


class User(AbstractBaseUser, PermissionsMixin):
    """
    A login account. It belongs to exactly one Person.

    Password handling, sessions and permissions come from Django. The only
    change is that people sign in with a phone number instead of a username.
    """

    person = models.OneToOneField(Person, on_delete=models.PROTECT, related_name="user_account")

    # The phone number used to sign in. It is always the same as the person's
    # phone number; the services in this module keep the two in step.
    phone = models.CharField(max_length=16, unique=True)

    is_active = models.BooleanField(default=True)

    # Staff of the platform itself (us), allowed into the platform admin.
    # This has nothing to do with being staff at a gym.
    is_staff = models.BooleanField(default=False)

    created_at = models.DateTimeField(auto_now_add=True)

    # Set when someone else chose the password (a new staff login or a reset).
    # The person must choose their own before doing anything else.
    must_change_password = models.BooleanField(default=False)

    objects = UserManager()

    USERNAME_FIELD = "phone"
    REQUIRED_FIELDS = []

    def __str__(self):
        return self.phone


class LoginThrottle(models.Model):
    """
    Counts wrong sign-in attempts for one phone number (see throttle.py).

    A row exists for any number that had a wrong attempt, whether or not an
    account exists for it, so this table never reveals who has an account.
    """

    phone = models.CharField(max_length=16, unique=True)
    failures = models.PositiveSmallIntegerField(default=0)

    # Wrong attempts are counted within a window that starts here.
    window_started_at = models.DateTimeField()

    # While this is in the future, sign-in for the number is refused.
    locked_until = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return self.phone


class SignInEvent(models.Model):
    """
    One line in the sign-in log: who tried to sign in, when, and what happened.

    Only platform administrators read this log. Entries are permanent for 12
    months (the database refuses to change them, or to delete one younger than
    that) and then `python manage.py prune_sign_in_log` removes them: the
    internet address and device are personal data, so they are not kept longer.

    Passwords are never recorded, not even wrong ones.
    """

    class Kind(models.TextChoices):
        SIGNED_IN = "signed_in", "Signed in"
        WRONG_PASSWORD = "wrong_password", "Wrong password"
        LOCKED = "locked", "Locked after wrong passwords"
        BLOCKED = "blocked", "Tried while locked"
        UNLOCKED = "unlocked", "Lock removed"
        SIGNED_OUT = "signed_out", "Signed out"
        ACCOUNT_CREATED = "account_created", "Account created"
        PASSWORD_RESET = "password_reset", "Password reset"
        PASSWORD_CHANGED = "password_changed", "Password changed"

    kind = models.CharField(max_length=20, choices=Kind.choices, db_index=True)

    # The phone number as the person typed it, in standard form. It may belong
    # to no account (someone guessing), which is worth seeing.
    phone = models.CharField(max_length=16, blank=True, db_index=True)

    # The account, when there is one.
    user = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    # The person's name when it happened, so the line still reads well later.
    name = models.CharField(max_length=120, blank=True)

    ip_address = models.GenericIPAddressField(null=True, blank=True)
    device = models.CharField(max_length=200, blank=True)

    # For example who removed a lock.
    note = models.CharField(max_length=200, blank=True)

    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"{self.created_at:%Y-%m-%d %H:%M} {self.kind} {self.phone}"


class DemoLogin(models.Model):
    """
    A short demo name and password (for example "gymowner") that signs in as a
    sample account, or opens a sample member's card. Only used when
    settings.DEMO_LOGINS is on (a developer's own computer). The sample
    account's real password is not changed.
    """

    name = models.CharField(max_length=40, unique=True)  # stored in lower case
    password = models.CharField(max_length=128)  # hashed, like any password
    user = models.ForeignKey(User, null=True, blank=True, on_delete=models.CASCADE)
    url = models.CharField(max_length=300, blank=True)  # for people without a login
    label = models.CharField(max_length=120, blank=True)

    def __str__(self):
        return self.name
