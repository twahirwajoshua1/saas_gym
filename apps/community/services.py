"""
Community rules: who may enter, who somebody is, which gyms they train at, and
the gym finder. Views call these; they hold no rules themselves.

Nothing here reads another gym's gym data. A person's gyms are known from
`GymLink`, written when they open Community from that gym.
"""

import math
import re
from dataclasses import dataclass
from datetime import date

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone

from apps.audit import services as audit
from apps.billing import services as billing
from apps.community import push
from apps.community.blocked_words import contains_blocked_word
from apps.community.models import (
    CrewMember,
    ExpertCredential,
    GymLink,
    Notification,
    Profile,
    ProfileKind,
)
from apps.core import tenant_db
from apps.corporate.models import Contract, ContractStatus, Employee
from apps.gyms.districts import DISTRICTS
from apps.gyms.models import Gym, PublicListing, Role, StaffAssignment
from apps.members import portal as member_portal
from apps.members import services as members
from apps.members.models import Member
from apps.members.services import InvalidDetails, is_under_18
from apps.modules import services as module_services
from apps.modules.catalog import COMMUNITY

USERNAME = re.compile(r"[a-z0-9_.]{3,30}")
ABOUT_MAX = 150
RESERVED_USERNAMES = frozenset(
    {
        "admin", "administrator", "support", "system", "staff", "coach", "coaches", "gymos",
        "moderator", "community", "official", "help", "root", "null", "everyone", "gym",
    }
)  # fmt: skip


class CommunityOff(Exception):
    """Community is not switched on for this gym (or for the gyms this person reaches it from)."""


class MayNotEnter(Exception):
    """Somebody who may not use the community. `reason` says why, for the screen."""

    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(reason)


# --- Who may enter ------------------------------------------------------------


def _link(profile: Profile, gym: Gym) -> None:
    GymLink.objects.get_or_create(profile=profile, gym=gym)


def _profile_for(person, kind: str) -> Profile:
    profile, made = Profile.objects.get_or_create(person=person, kind=kind)
    if made:
        # A person who is already verified keeps the badge on a profile made later.
        found = ExpertCredential.objects.filter(person=person, status="approved").first()
        if found is not None:
            profile.verified_as = found.get_profession_display()
            profile.save(update_fields=["verified_as"])
    if profile.removed_at is not None:
        raise MayNotEnter("removed")
    return profile


def member_may_enter(member: Member) -> bool:
    """Whether the member's app shows the Community tab: the entry rule, with no side effects."""
    return module_services.is_enabled(member.gym, COMMUNITY) and (
        members.is_active_member(member) or billing.payments_for(member).exists()
    )


@transaction.atomic
def enter_as_member(member: Member) -> Profile:
    """
    A member enters from their own card. Anybody who has ever paid may; a
    person who joined and never paid may not (decision 0044).
    """
    gym = member.gym
    if not module_services.is_enabled(gym, COMMUNITY):
        raise CommunityOff()
    if not (members.is_active_member(member) or billing.payments_for(member).exists()):
        raise MayNotEnter("never_paid")
    profile = _profile_for(member.person, ProfileKind.MEMBER)
    if member.date_of_birth:
        # The gym's record is the source of the age; the profile only follows it.
        profile.birth_date = member.date_of_birth
        profile.parent_consent = bool(member.parent_consent) and is_under_18(member.date_of_birth)
        profile.save(update_fields=["birth_date", "parent_consent"])
    _link(profile, gym)
    return profile


def gyms_of_employee(employee: Employee, on: date | None = None) -> list[Gym]:
    """The gyms where this employee's company has a running contract and Community is on."""
    day = on or timezone.localdate()
    found = []
    contracts = Contract.objects.filter(
        company_id=employee.company_id, status=ContractStatus.APPROVED, start_date__lte=day
    ).select_related("gym")
    for contract in contracts:
        if not contract.is_running(day) or contract.gym in found:
            continue
        # The gym's switches are that gym's own rows: tell the database which gym is meant
        # (it is one of the company's own contract gyms, so this is already verified).
        tenant_db.set_current_gym(contract.gym_id)
        if module_services.is_enabled(contract.gym, COMMUNITY):
            found.append(contract.gym)
    return found


@transaction.atomic
def enter_as_employee(employee: Employee) -> tuple[Profile, list[Gym]]:
    """
    An employee enters from their own card. The company pays, so they are
    treated like a paying member, at the gyms their company has a running
    contract with.
    """
    if not employee.is_active:
        raise MayNotEnter("not_active")
    gyms = gyms_of_employee(employee)
    if not gyms:
        raise CommunityOff()
    profile = _profile_for(employee.person, ProfileKind.MEMBER)
    for gym in gyms:
        _link(profile, gym)
    return profile, gyms


def may_post_for_gym(assignment: StaffAssignment | None) -> bool:
    """The owner always may; another staff member only when the owner has allowed it."""
    return assignment is not None and assignment.may_post_for_gym


def _gym_username(gym: Gym) -> str:
    """A free username made from the gym's name, for example "uptownn_gym"."""
    base = re.sub(r"[^a-z0-9_.]+", "_", gym.name.lower()).strip("_.")[:24] or "gym"
    base = (base + "_gym")[:26] if len(base) < 3 or base in RESERVED_USERNAMES else base
    name, number = base, 1
    while name in RESERVED_USERNAMES or Profile.objects.filter(username=name).exists():
        number += 1
        name = f"{base}{number}"
    return name


def gym_profile(gym: Gym) -> Profile:
    """The gym's own community profile, made the first time it is needed."""
    profile = Profile.objects.filter(kind=ProfileKind.GYM, gym=gym).first()
    if profile is None:
        profile = Profile.objects.create(kind=ProfileKind.GYM, gym=gym, username=_gym_username(gym))
        _link(profile, gym)
    if profile.removed_at is not None:
        raise MayNotEnter("removed")
    return profile


@transaction.atomic
def enter_as_staff(assignment: StaffAssignment) -> Profile:
    """
    Staff enter with their login. A coach is always a coach. Anybody else gets in
    only to post as the gym, and only when they are allowed to.
    """
    if assignment is None or not assignment.is_active:
        raise PermissionDenied("Only staff of this gym use the community from the staff side.")
    if assignment.role != Role.TRAINER and not may_post_for_gym(assignment):
        raise PermissionDenied("The owner has not allowed you to post for the gym.")
    if not module_services.is_enabled(assignment.gym, COMMUNITY):
        raise CommunityOff()
    if assignment.role == Role.TRAINER:
        profile = _profile_for(assignment.person, ProfileKind.TRAINER)
        _link(profile, assignment.gym)
        return profile
    return gym_profile(assignment.gym)


# --- Age and what each age may do -------------------------------------------------


def needs_birth_date(profile: Profile) -> bool:
    """Members and employees are asked for a date of birth the first time if the gym has none."""
    return profile.kind == ProfileKind.MEMBER and profile.birth_date is None


def is_minor(profile: Profile, today: date | None = None) -> bool:
    """Under 18 today. Turns adult on the 18th birthday with no job to run."""
    return is_under_18(profile.birth_date, today)


def can_take_part(profile: Profile) -> bool:
    """May post, enter challenges, join meet-ups, form a crew and message."""
    if profile.removed_at is not None or profile.kind == ProfileKind.GYM:
        # A gym only posts (see can_post); it has no crew, challenges or messages.
        return False
    return not is_minor(profile) or profile.parent_consent


def can_post(profile: Profile) -> bool:
    """A person who may take part, or the gym itself (unless stopped by us)."""
    if profile.kind == ProfileKind.GYM:
        return profile.removed_at is None and not profile.posting_blocked
    return can_take_part(profile) and not profile.posting_blocked


def require_taking_part(profile: Profile) -> None:
    """Stop an under-18 without a parent's consent (and anybody stopped by us) from taking part."""
    if profile.posting_blocked:
        raise PermissionDenied("You can look around, but you cannot post right now.")
    if not can_take_part(profile):
        raise PermissionDenied("Ask reception to record your parent or guardian's agreement.")


@transaction.atomic
def set_birth_date(
    profile: Profile, *, born: date, parent_consent: bool = False, member: Member | None = None
) -> Profile:
    """Record the date of birth asked on the first visit. A member's gym record is updated too."""
    if born > timezone.localdate() or born.year < 1900:
        raise InvalidDetails("birth_date", "invalid")
    if profile.birth_date is not None:
        raise InvalidDetails("birth_date", "already_known")
    profile.birth_date = born
    profile.parent_consent = bool(parent_consent) and is_under_18(born)
    profile.save(update_fields=["birth_date", "parent_consent"])
    if member is not None and member.date_of_birth is None:
        member_portal.add_age_and_gender(
            member=member, date_of_birth=born, parent_consent=profile.parent_consent
        )
    return profile


# --- Username, about, photo -----------------------------------------------------


def clean_username(text: str) -> str:
    username = (text or "").strip().lower()
    if not USERNAME.fullmatch(username):
        raise InvalidDetails("username", "invalid")
    if username in RESERVED_USERNAMES:
        raise InvalidDetails("username", "reserved")
    if contains_blocked_word(username):
        raise InvalidDetails("username", "blocked")
    return username


@transaction.atomic
def choose_username(profile: Profile, username: str, *, gym: Gym | None = None) -> Profile:
    """Pick the name others see. Anybody may; it must be free."""
    clean = clean_username(username)
    if Profile.objects.filter(username=clean).exclude(pk=profile.pk).exists():
        raise InvalidDetails("username", "taken")
    profile.username = clean
    profile.save(update_fields=["username"])
    return profile


@transaction.atomic
def set_photo(profile: Profile, jpeg: bytes | None) -> Profile:
    """Keep this (already cleaned) picture as the profile picture, or none."""
    profile.photo = jpeg
    profile.save(update_fields=["photo"])
    return profile


MONTH_NAMES = [
    (1, "January"), (2, "February"), (3, "March"), (4, "April"), (5, "May"), (6, "June"),
    (7, "July"), (8, "August"), (9, "September"), (10, "October"), (11, "November"),
    (12, "December"),
]  # fmt: skip


def birth_years() -> list[int]:
    """Newest first, from about ten years old."""
    year = timezone.localdate().year
    return list(range(year - 10, year - 100, -1))


def parse_birth(day, month, year) -> date:
    """A date from the three lists, or InvalidDetails("birth_date", "invalid")."""
    try:
        return date(int(year), int(month), int(day))
    except (TypeError, ValueError):
        raise InvalidDetails("birth_date", "invalid") from None


@transaction.atomic
def set_about(profile: Profile, about: str) -> Profile:
    text = " ".join((about or "").split())
    if len(text) > ABOUT_MAX:
        raise InvalidDetails("about", "too_long")
    if contains_blocked_word(text):
        raise InvalidDetails("about", "blocked")
    profile.about = text
    profile.save(update_fields=["about"])
    return profile


# --- The gym finder -------------------------------------------------------------------


@dataclass(frozen=True)
class FoundGym:
    name: str
    district: str
    site_slug: str
    street_address: str
    kilometres: float | None


def _distance_km(lat1, lon1, lat2, lon2) -> float:
    """Straight-line distance between two points on the earth, in kilometres."""
    p1, p2 = math.radians(float(lat1)), math.radians(float(lat2))
    dp, dl = p2 - p1, math.radians(float(lon2) - float(lon1))
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(a))


def find_gyms(*, district: str = "", near: tuple[float, float] | None = None) -> list[FoundGym]:
    """
    Gyms whose public page is on, in a district or near a point. The point is
    used for this one answer and **never stored**.
    """
    if district and district not in DISTRICTS:
        raise InvalidDetails("district", "invalid")
    rows = PublicListing.objects.all()
    if district:
        rows = rows.filter(district=district)
    found = []
    for row in rows:
        km = None
        if near is not None and row.latitude is not None and row.longitude is not None:
            km = round(_distance_km(near[0], near[1], row.latitude, row.longitude), 1)
        found.append(FoundGym(row.name, row.district, row.site_slug, row.street_address, km))
    if near is not None:
        found.sort(key=lambda g: (g.kilometres is None, g.kilometres or 0, g.name))
    else:
        found.sort(key=lambda g: g.name)
    return found


def parse_point(latitude: str, longitude: str) -> tuple[float, float] | None:
    """A point from what the phone sent, or None if it does not look like one."""
    try:
        lat, lon = float(latitude), float(longitude)
    except (TypeError, ValueError):
        return None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    return lat, lon


def crew_ids(profile: Profile) -> set[int]:
    """Everybody who is in at least one crew with this person."""
    mine = CrewMember.objects.filter(profile=profile).values("crew_id")
    return set(
        CrewMember.objects.filter(crew_id__in=mine)
        .exclude(profile=profile)
        .values_list("profile_id", flat=True)
    )


def notify(recipient: Profile, kind: str, text: str, link_name: str = "", link_arg: str = ""):
    """
    Put something in a person's notifications and, once the action is saved, push a
    short generic message to their phones (if push is set up).
    """
    made = Notification.objects.create(
        recipient=recipient, kind=kind, text=text[:200], link_name=link_name, link_arg=link_arg
    )
    transaction.on_commit(lambda: push.send_for(made))
    return made


def unread_count(profile: Profile) -> int:
    return Notification.objects.filter(recipient=profile, read_at__isnull=True).count()


def notifications_for(profile: Profile, limit: int = 50):
    return Notification.objects.filter(recipient=profile)[:limit]


def mark_notifications_read(profile: Profile) -> None:
    Notification.objects.filter(recipient=profile, read_at__isnull=True).update(
        read_at=timezone.now()
    )


def shared_gym_ids(one: Profile, other: Profile) -> set[int]:
    """Gyms both people are linked to. Used only for rules; never shown."""
    return linked_gym_ids(one) & linked_gym_ids(other)


# --- Looking at a profile -----------------------------------------------------------------


def linked_gym_ids(profile: Profile) -> set[int]:
    return set(profile.gym_links.values_list("gym_id", flat=True))


def record_gym_change(profile: Profile, gym: Gym, summary: str, action: str) -> None:
    """One line in the opening gym's audit log (the web role can only write its own gym's)."""
    audit.record(action=action, summary=summary, gym=gym, actor=profile.person, target=profile)
