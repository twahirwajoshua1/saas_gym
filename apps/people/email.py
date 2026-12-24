"""
A person's own email address: optional, and confirmed by a link (decision 0053).

Email is never needed to use the app; the phone number is how gyms know people.
A confirmed email lets the system send a lost card link or a password reset to
the person themselves. Nothing here pretends: if no mailbox is set up in .env,
nothing is sent and the caller says so.
"""

import logging

from django.conf import settings
from django.core import signing
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.core.validators import validate_email
from django.db import transaction

from apps.people.models import Person

log = logging.getLogger(__name__)

CONFIRM_SALT = "people.email.confirm"
CONFIRM_DAYS = 3


class BadEmail(Exception):
    """The address typed is not an email address."""


def is_set_up() -> bool:
    """Is a mailbox to send from configured on this server (in .env)?"""
    return bool(settings.EMAIL_HOST and settings.DEFAULT_FROM_EMAIL)


def clean(address: str) -> str:
    address = (address or "").strip().lower()
    try:
        validate_email(address)
    except ValidationError as error:
        raise BadEmail() from error
    return address


@transaction.atomic
def set_email(person: Person, address: str) -> str:
    """
    Store the person's email (or remove it when blank). A new address is not
    confirmed until its link is opened. Returns the address stored.
    """
    address = clean(address) if (address or "").strip() else ""
    if address != person.email:
        person.email = address
        person.save(update_fields=["email", "updated_at"])
    return address


def confirmation_code(person: Person) -> str:
    """The signed part of the confirmation link: which person, which address."""
    return signing.dumps({"p": str(person.public_id), "e": person.email}, salt=CONFIRM_SALT)


@transaction.atomic
def confirm(code: str) -> Person | None:
    """
    Open a confirmation link. Returns the person, or None if the link is
    broken, older than three days, or for an address the person has since changed.
    """
    try:
        data = signing.loads(code, salt=CONFIRM_SALT, max_age=CONFIRM_DAYS * 24 * 3600)
    except signing.BadSignature:
        return None
    person = Person.objects.filter(public_id=data.get("p")).first()
    if person is None or not person.email or person.email != data.get("e"):
        return None
    if not person.email_confirmed:
        person.confirmed_email = person.email
        person.save(update_fields=["confirmed_email", "updated_at"])
    return person


def send(to: str, subject: str, body: str) -> bool:
    """Send one plain email. False (and logged) if there is no mailbox or it fails."""
    if not is_set_up() or not to:
        return False
    try:
        send_mail(subject, body, settings.DEFAULT_FROM_EMAIL, [to])
    except Exception:
        log.exception("Could not send an email")
        return False
    return True


def send_confirmation(person: Person, link: str) -> bool:
    return send(
        person.email,
        "Confirm your email",
        f"Hello {person.full_name},\n\n"
        "Open this link to confirm this is your email address:\n"
        f"{link}\n\n"
        f"The link works for {CONFIRM_DAYS} days. If you did not ask for this, ignore this email.",
    )


def people_with_confirmed(address: str) -> list[Person]:
    """Everyone whose confirmed email is this address (usually one person)."""
    try:
        address = clean(address)
    except BadEmail:
        return []
    found = Person.objects.filter(email__iexact=address, confirmed_email__iexact=address)
    return list(found)
