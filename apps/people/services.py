"""Business rules for people. Screens and other modules call these functions."""

from django.db import IntegrityError, transaction

from apps.people.models import Person
from apps.people.phones import InvalidPhoneNumber, normalize_phone


class DuplicatePhoneNumber(Exception):
    """Someone with this phone number is already registered."""


class InvalidPersonDetails(ValueError):
    """The details given for a person are incomplete or wrong."""


def find_person_by_phone(phone: str) -> Person | None:
    """Return the person with this phone number, or None if there is nobody."""
    try:
        standard_phone = normalize_phone(phone)
    except InvalidPhoneNumber:
        return None
    return Person.objects.filter(phone=standard_phone).first()


def create_person(*, full_name: str, phone: str, email: str = "") -> Person:
    """
    Register a new person.

    Raises InvalidPhoneNumber, InvalidPersonDetails or DuplicatePhoneNumber.
    """
    full_name = " ".join((full_name or "").split())
    if not full_name:
        raise InvalidPersonDetails("A person needs a name.")

    standard_phone = normalize_phone(phone)

    if Person.objects.filter(phone=standard_phone).exists():
        raise DuplicatePhoneNumber(f"{standard_phone} is already registered.")

    try:
        # The database also refuses duplicates. This covers the rare case of
        # two receptionists registering the same number at the same moment.
        with transaction.atomic():
            return Person.objects.create(
                full_name=full_name, phone=standard_phone, email=(email or "").strip()
            )
    except IntegrityError as error:
        raise DuplicatePhoneNumber(f"{standard_phone} is already registered.") from error


def change_phone(*, person: Person, new_phone: str) -> str:
    """
    Change a person's phone number, for example after a new SIM card.

    Returns the old (normalized) number, so the caller can record it. Raises
    InvalidPhoneNumber or DuplicatePhoneNumber. This function has no notion of
    who is allowed to do it or why: that belongs to the caller, which knows
    the gym and the role.
    """
    standard_phone = normalize_phone(new_phone)
    old_phone = person.phone
    if standard_phone == old_phone:
        return old_phone

    try:
        with transaction.atomic():
            if Person.objects.filter(phone=standard_phone).exclude(pk=person.pk).exists():
                raise DuplicatePhoneNumber(f"{standard_phone} is already registered.")
            person.phone = standard_phone
            person.save(update_fields=["phone"])
    except IntegrityError as error:
        raise DuplicatePhoneNumber(f"{standard_phone} is already registered.") from error
    return old_phone
