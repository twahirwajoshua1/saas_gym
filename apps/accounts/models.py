from django.contrib.auth.models import AbstractBaseUser, BaseUserManager, PermissionsMixin
from django.db import models

from apps.accounts import usernames
from apps.people.models import Person
from apps.people.phones import normalize_phone


class UserManager(BaseUserManager):
    """Creates user accounts. Django calls this when it needs to make a user."""

    def create_user(self, phone, password=None, *, person, username=None, **extra_fields):
        if not username:
            username = usernames.unique_username(
                person.full_name, taken=lambda name: self.filter(username=name).exists()
            )
        user = self.model(
            phone=normalize_phone(phone),
            person=person,
            username=usernames.clean(username),
            **extra_fields,
        )
        # set_password stores a scrambled (hashed) version, never the password itself.
        user.set_password(password)
        user.save(using=self._db)
        return user


class User(AbstractBaseUser, PermissionsMixin):
    """
    A login account. It belongs to exactly one Person.

    Password handling, sessions and permissions come from Django. People sign
    in with a username (see usernames.py); company officers may use their email.
    The phone number is kept for contact only, never for signing in.
    """

    person = models.OneToOneField(Person, on_delete=models.PROTECT, related_name="user_account")

    # What the person types to sign in. Lower case, unique on the whole platform.
    username = models.CharField(max_length=usernames.MAX_LENGTH, unique=True)

    # Company officers sign in with this. Empty for everyone else.
    email = models.CharField(max_length=254, blank=True)

    # The person's phone number, kept in step by the services in this module.
    # For contact only: it is not used to sign in.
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

    USERNAME_FIELD = "username"
    REQUIRED_FIELDS = []

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["email"], condition=~models.Q(email=""), name="one_account_per_email"
            ),
        ]

    def __str__(self):
        return self.username


class LoginThrottle(models.Model):
    """
    Counts wrong sign-in attempts for one username or email (see throttle.py).

    A row exists for any name that had a wrong attempt, whether or not an
    account exists for it, so this table never reveals who has an account.
    """

    key = models.CharField(max_length=254, unique=True)
    failures = models.PositiveSmallIntegerField(default=0)

    # Wrong attempts are counted within a window that starts here.
    window_started_at = models.DateTimeField()

    # While this is in the future, sign-in for the number is refused.
    locked_until = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return self.key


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
        ACCOUNT_CHANGED = "account_changed", "Username or email changed"
        CODE_SET = "code_set", "Authenticator app set up"
        CODE_WRONG = "code_wrong", "Wrong authenticator code"
        CODE_REMOVED = "code_removed", "Authenticator app removed"

    kind = models.CharField(max_length=20, choices=Kind.choices, db_index=True)

    # The username or email as the person typed it (lower case). It may belong
    # to no account (someone guessing), which is worth seeing.
    identifier = models.CharField(max_length=254, blank=True, db_index=True)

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
        return f"{self.created_at:%Y-%m-%d %H:%M} {self.kind} {self.identifier}"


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


class AlertAddress(models.Model):
    """
    An email address of the platform team that is told when a community report arrives.
    Kept in the admin pages, so it can change whenever a mailbox is lost or replaced.
    The email only says that a report is waiting, never what it is about. These are
    the team's own addresses, never a member's.
    """

    email = models.EmailField(unique=True)
    added_by = models.ForeignKey(Person, null=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["email"]

    def __str__(self):
        return self.email


class SignInCode(models.Model):
    """
    A platform administrator's authenticator app (decision 0053, question 8):
    after the password, a 6-digit code that changes every 30 seconds. The
    secret is shown once, as a QR code, when it is set up. Removing it is done
    by another platform administrator or on the server, and is logged.
    """

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="sign_in_code")
    secret = models.CharField(max_length=64)  # base32, as authenticator apps expect
    confirmed_at = models.DateTimeField(null=True, blank=True)
    last_step = models.BigIntegerField(default=0)  # a code is accepted once only
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Sign-in code for user {self.user_id}"
