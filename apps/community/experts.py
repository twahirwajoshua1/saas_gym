"""
Verified badges for experts (nutritionists, doctors, physiotherapists, personal trainers).

Anybody in the community may post. A person who is a professional may ask for a badge:
they pick their profession and send a picture of their proof; platform staff check it and
approve or refuse. The picture is deleted at once when the decision is made. An approved
person's badge shows on every profile they have. Without a badge nobody may show a title.
"""

import secrets

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone

from apps.audit import services as audit
from apps.community import images, moderation
from apps.community import services as community
from apps.community.blocked_words import contains_blocked_word
from apps.community.models import (
    ExpertAccess,
    ExpertCredential,
    ExpertStatus,
    Profession,
    Profile,
    ProfileKind,
)
from apps.members.services import InvalidDetails
from apps.people import services as people_services
from apps.people.phones import InvalidPhoneNumber, normalize_phone

NOTE_MAX = 150
REASON_MAX = 150
PROOF_SIDE = 1600


def credential_of(profile: Profile) -> ExpertCredential | None:
    if profile.person_id is None:
        return None
    return ExpertCredential.objects.filter(person_id=profile.person_id).first()


def _set_badge(person_id: int, label: str) -> None:
    Profile.objects.filter(person_id=person_id).update(verified_as=label)


@transaction.atomic
def apply(
    profile: Profile, *, profession: str, proof: bytes | None, note: str = ""
) -> ExpertCredential:
    """Ask for a badge. A person has one request; a refused or taken-away one can be sent again."""
    community.require_taking_part(profile)
    if profile.person_id is None:
        raise PermissionDenied("The gym itself cannot ask for a professional badge.")
    if profession not in Profession.values:
        raise InvalidDetails("profession", "invalid")
    note = " ".join((note or "").split())
    if len(note) > NOTE_MAX:
        raise InvalidDetails("note", "too_long")
    if contains_blocked_word(note):
        raise InvalidDetails("note", "blocked")
    jpeg = images.clean_photo(proof or b"", longest_side=PROOF_SIDE)
    found = credential_of(profile)
    if found is not None and found.status in (ExpertStatus.PENDING, ExpertStatus.APPROVED):
        raise InvalidDetails("profession", "already_asked")
    if found is None:
        found = ExpertCredential(person_id=profile.person_id)
    found.profession, found.note, found.proof = profession, note, jpeg
    found.status, found.reason = ExpertStatus.PENDING, ""
    found.decided_at, found.decided_by = None, None
    found.applied_at = timezone.now()
    found.save()
    return found


# --- What platform staff do ---


def waiting(user):
    moderation.require_platform_staff(user)
    return ExpertCredential.objects.filter(status=ExpertStatus.PENDING).select_related("person")


def one(user, credential_id: int) -> ExpertCredential:
    moderation.require_platform_staff(user)
    return ExpertCredential.objects.select_related("person").get(pk=credential_id)


def open_count(user) -> int:
    if not (user and user.is_authenticated and user.is_staff):
        return 0
    return ExpertCredential.objects.filter(status=ExpertStatus.PENDING).count()


def _decide(user, credential: ExpertCredential, status: str, reason: str = "") -> None:
    credential.status = status
    credential.reason = reason
    credential.proof = None  # the picture is not kept once it has been checked
    credential.decided_at = timezone.now()
    credential.decided_by = user.person
    credential.save()


@transaction.atomic
def approve(user, credential: ExpertCredential) -> None:
    moderation.require_platform_staff(user)
    if credential.status != ExpertStatus.PENDING:
        raise InvalidDetails("credential", "not_waiting")
    _decide(user, credential, ExpertStatus.APPROVED)
    _set_badge(credential.person_id, Profession(credential.profession).label)
    audit.record(
        action="community.expert_verified",
        summary=f"Verified {credential.person.full_name} as {credential.get_profession_display()}",
        gym=None,
        actor=user.person,
        target=credential,
    )


@transaction.atomic
def refuse(user, credential: ExpertCredential, reason: str = "") -> None:
    moderation.require_platform_staff(user)
    if credential.status != ExpertStatus.PENDING:
        raise InvalidDetails("credential", "not_waiting")
    _decide(user, credential, ExpertStatus.REFUSED, " ".join(reason.split())[:REASON_MAX])
    audit.record(
        action="community.expert_refused",
        summary=(
            f"Did not verify {credential.person.full_name} as {credential.get_profession_display()}"
        ),
        gym=None,
        actor=user.person,
        target=credential,
    )


@transaction.atomic
def revoke(user, credential: ExpertCredential, reason: str = "") -> None:
    """Take a badge away, for example when it turns out to be false."""
    moderation.require_platform_staff(user)
    if credential.status != ExpertStatus.APPROVED:
        raise InvalidDetails("credential", "not_verified")
    _decide(user, credential, ExpertStatus.REVOKED, " ".join(reason.split())[:REASON_MAX])
    _set_badge(credential.person_id, "")
    audit.record(
        action="community.expert_revoked",
        summary=f"Took the badge from {credential.person.full_name}",
        gym=None,
        actor=user.person,
        target=credential,
    )


# --- Experts the platform team signs up directly (decided 2026-12-24) --------------


def access_for_token(token: str) -> ExpertAccess | None:
    if not token or len(token) < 32:
        return None
    return (
        ExpertAccess.objects.filter(token=token, revoked_at__isnull=True)
        .select_related("person")
        .first()
    )


@transaction.atomic
def sign_up_expert(user, *, full_name: str, phone: str, profession: str) -> ExpertAccess:
    """
    Make a verified expert who belongs to no gym, with a personal link. Platform
    staff only, after speaking to them. A person who already has a link gets a
    new one (the old one stops working).
    """
    moderation.require_platform_staff(user)
    if profession not in Profession.values:
        raise InvalidDetails("profession", "invalid")
    try:
        standard = normalize_phone(phone)
    except InvalidPhoneNumber:
        raise InvalidDetails("phone", "invalid") from None
    person = people_services.find_person_by_phone(standard)
    if person is None:
        try:
            person = people_services.create_person(full_name=full_name, phone=standard)
        except people_services.InvalidPersonDetails:
            raise InvalidDetails("full_name", "required") from None
    credential, _ = ExpertCredential.objects.get_or_create(
        person=person, defaults={"profession": profession}
    )
    credential.profession = profession
    credential.status = ExpertStatus.APPROVED
    credential.reason = ""
    credential.proof = None
    credential.decided_at = timezone.now()
    credential.decided_by = user.person
    credential.save()
    _set_badge(person.id, Profession(profession).label)
    access, _ = ExpertAccess.objects.update_or_create(
        person=person,
        defaults={
            "token": secrets.token_urlsafe(32),
            "created_by": user.person,
            "revoked_at": None,
        },
    )
    audit.record(
        action="community.expert_signed_up",
        summary=f"Signed up {person.full_name} as {credential.get_profession_display()}",
        gym=None,
        actor=user.person,
        target=credential,
    )
    return access


@transaction.atomic
def revoke_access(user, access: ExpertAccess) -> None:
    """Take the personal link away. The badge stays unless taken away separately."""
    moderation.require_platform_staff(user)
    access.revoked_at = timezone.now()
    access.save(update_fields=["revoked_at"])


def enter_as_expert(access: ExpertAccess) -> Profile:
    return community._profile_for(access.person, ProfileKind.MEMBER)


def signed_up_experts():
    return ExpertAccess.objects.select_related("person", "person__credential").order_by(
        "-created_at"
    )
