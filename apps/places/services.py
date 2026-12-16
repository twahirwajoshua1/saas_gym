"""
Places: all the rules in one place.

Who may use a place is read from the member's running membership: if the
place names a service, the membership must include it. Booking a time keeps
the place from being overfull. Screens only collect what a person typed.
"""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from django.db import transaction
from django.utils import timezone

from apps.audit import services as audit
from apps.gyms.models import Branch, Gym, StaffAssignment
from apps.gyms.permissions import MANAGER_ROLES, require_role
from apps.members import services as members
from apps.members.models import Member, Service
from apps.members.services import InvalidDetails
from apps.places.models import Place, PlaceBooking, PlaceKind, PlaceUse, PlaceVisit

# How far ahead a member may book, and how long before the time they may still
# give the place up.
BOOK_AHEAD_DAYS = 7
CLOSES_MINUTES = 30


class PlaceFull(Exception):
    """Every lane or place at that time is taken."""


class NotAllowed(Exception):
    """The member may not use this place: see `reason` (as in `Access`)."""

    def __init__(self, place: Place, reason: str = "not_in_package"):
        self.place = place
        self.reason = reason
        super().__init__(f"Not allowed ({reason}): {place.name}")


class TooLate(Exception):
    """The time has gone, or is too close to give up."""


def _same_gym(by: StaffAssignment, thing) -> None:
    if thing.gym_id != by.gym_id:
        raise InvalidDetails("gym", "other_gym")


def places_for(gym: Gym, *, branch: Branch | None = None, active_only: bool = True):
    found = Place.objects.for_gym(gym).select_related("branch", "service")
    if branch is not None:
        found = found.filter(branch=branch)
    return found.filter(is_active=True) if active_only else found


def save_place(
    *,
    by: StaffAssignment,
    branch: Branch,
    name: str,
    kind: str,
    use: str,
    place: Place | None = None,
    slot_minutes: int = 60,
    units: int = 1,
    people_per_unit: int = 1,
    opens_at: time = time(6, 0),
    closes_at: time = time(21, 0),
    pool_length_m: int | None = None,
    service: Service | None = None,
) -> Place:
    """Write a place down, or change one. Managers and the owner."""
    require_role(by, MANAGER_ROLES)
    _same_gym(by, branch)
    if service is not None:
        _same_gym(by, service)
    name = " ".join((name or "").split())
    if not name:
        raise InvalidDetails("name", "required")
    if kind not in PlaceKind.values:
        raise InvalidDetails("kind", "invalid")
    if use not in PlaceUse.values:
        raise InvalidDetails("use", "invalid")
    try:
        slot_minutes, units, people_per_unit = int(slot_minutes), int(units), int(people_per_unit)
    except (TypeError, ValueError) as error:
        raise InvalidDetails("units", "invalid") from error
    if not 10 <= slot_minutes <= 240:
        raise InvalidDetails("slot_minutes", "out_of_range")
    if not 1 <= units <= 30 or not 1 <= people_per_unit <= 100:
        raise InvalidDetails("units", "out_of_range")
    if closes_at <= opens_at:
        raise InvalidDetails("closes_at", "before_opening")
    if pool_length_m in ("", None) or kind != PlaceKind.POOL:
        pool_length_m = None
    elif not 10 <= int(pool_length_m) <= 100:
        raise InvalidDetails("pool_length_m", "out_of_range")
    else:
        pool_length_m = int(pool_length_m)

    clash = Place.objects.for_gym(by.gym).filter(branch=branch, name__iexact=name)
    if place is not None:
        _same_gym(by, place)
        clash = clash.exclude(pk=place.pk)
    if clash.exists():
        raise InvalidDetails("name", "taken")

    with transaction.atomic():
        row = place or Place(gym=by.gym)
        row.branch, row.name, row.kind, row.use = branch, name, kind, use
        row.slot_minutes, row.units, row.people_per_unit = slot_minutes, units, people_per_unit
        row.opens_at, row.closes_at = opens_at, closes_at
        row.pool_length_m, row.service = pool_length_m, service
        row.save()
        audit.record(
            action="place.saved" if place else "place.added",
            summary=f"{name} ({row.get_kind_display()})",
            gym=by.gym,
            actor=by.person,
            target=row,
        )
    return row


def set_place_active(*, by: StaffAssignment, place: Place, active: bool) -> Place:
    require_role(by, MANAGER_ROLES)
    _same_gym(by, place)
    place.is_active = active
    place.save(update_fields=["is_active"])
    audit.record(
        action="place.shown" if active else "place.archived",
        summary=place.name,
        gym=by.gym,
        actor=by.person,
        target=place,
    )
    return place


# --- Who may use what ----------------------------------------------------------


@dataclass
class Access:
    allowed: bool
    # "no_membership" or "not_in_package" when not allowed.
    reason: str = ""
    price_rwf: int | None = None  # what one use costs at the desk, when known


def access_for(member: Member, place: Place, day: date | None = None) -> Access:
    """
    Does the member's membership let them use this place on `day` (today if
    not given)? A membership that is frozen that day does not.
    """
    day = day or timezone.localdate()
    running = members.current_membership(member, on=day)
    if running is None:
        return Access(False, "no_membership")
    if members.freeze_on(running, day) is not None:
        return Access(False, "frozen")
    if place.service_id is None:
        return Access(True)
    if running.service_links.filter(service_id=place.service_id).exists():
        return Access(True)
    return Access(False, "not_in_package", place.service.price_rwf)


# --- Booking a time ------------------------------------------------------------


@dataclass
class Time:
    at: time
    left: int

    @property
    def label(self) -> str:
        return f"{self.at:%H:%M}"


def _taken(place: Place, day: date) -> dict[time, int]:
    counts: dict[time, int] = {}
    for starts in (
        PlaceBooking.objects.for_gym(place.gym)
        .filter(place=place, held_on=day, cancelled_at__isnull=True)
        .values_list("starts_at", flat=True)
    ):
        counts[starts] = counts.get(starts, 0) + 1
    return counts


def free_times(place: Place, day: date) -> list[Time]:
    """The start times on a day with room left, from opening to closing."""
    if not place.is_booked or not place.is_active:
        return []
    now = timezone.localtime()
    taken = _taken(place, day)
    found: list[Time] = []
    at = datetime.combine(day, place.opens_at)
    closes = datetime.combine(day, place.closes_at)
    step = timedelta(minutes=place.slot_minutes)
    while at + step <= closes:
        left = place.capacity - taken.get(at.time(), 0)
        gone = day == now.date() and at.time() <= now.time()
        if left > 0 and not gone:
            found.append(Time(at.time(), left))
        at += step
    return found


def _assign_unit(place: Place, day: date, at: time) -> int | None:
    """Pick a free lane or court when each is for one person."""
    if place.units == 1 or place.people_per_unit != 1:
        return None
    used = set(
        PlaceBooking.objects.for_gym(place.gym)
        .filter(place=place, held_on=day, starts_at=at, cancelled_at__isnull=True)
        .values_list("unit", flat=True)
    )
    return next((n for n in range(1, place.units + 1) if n not in used), None)


@transaction.atomic
def book(*, member: Member, place: Place, day: date, at: time) -> PlaceBooking:
    """A member books a time. The place is locked while we count, so nobody is overbooked."""
    if place.gym_id != member.gym_id:
        raise InvalidDetails("gym", "other_gym")
    place = Place.objects.select_for_update().get(pk=place.pk)
    if not place.is_booked or not place.is_active:
        raise InvalidDetails("place", "not_bookable")
    today = timezone.localdate()
    if not today <= day <= today + timedelta(days=BOOK_AHEAD_DAYS):
        raise InvalidDetails("held_on", "out_of_range")
    access = access_for(member, place, day)
    if not access.allowed:
        raise NotAllowed(place, access.reason)
    if not any(slot.at == at for slot in free_times(place, day)):
        if any(slot.at == at for slot in _all_times(place, day)):
            raise PlaceFull
        raise TooLate
    if (
        PlaceBooking.objects.for_gym(member.gym)
        .filter(place=place, member=member, held_on=day, starts_at=at, cancelled_at__isnull=True)
        .exists()
    ):
        raise InvalidDetails("held_on", "already_booked")
    booking = PlaceBooking.objects.create(
        gym=member.gym,
        place=place,
        member=member,
        held_on=day,
        starts_at=at,
        unit=_assign_unit(place, day, at),
    )
    return booking


def _all_times(place: Place, day: date) -> list[Time]:
    out = []
    at = datetime.combine(day, place.opens_at)
    closes = datetime.combine(day, place.closes_at)
    step = timedelta(minutes=place.slot_minutes)
    while at + step <= closes:
        out.append(Time(at.time(), 0))
        at += step
    return out


@transaction.atomic
def cancel(*, member: Member, booking: PlaceBooking) -> PlaceBooking:
    if booking.member_id != member.pk:
        raise InvalidDetails("booking", "not_yours")
    if booking.cancelled_at is not None:
        return booking
    starts = timezone.make_aware(datetime.combine(booking.held_on, booking.starts_at))
    if starts - timedelta(minutes=CLOSES_MINUTES) < timezone.now():
        raise TooLate
    booking.cancelled_at = timezone.now()
    booking.save(update_fields=["cancelled_at"])
    return booking


def bookings_for(member: Member, *, upcoming_only: bool = True):
    found = (
        PlaceBooking.objects.for_gym(member.gym)
        .filter(member=member, cancelled_at__isnull=True)
        .select_related("place")
    )
    if upcoming_only:
        found = found.filter(held_on__gte=timezone.localdate())
    return found


# --- Walking in ----------------------------------------------------------------


def check_in(*, member: Member, place: Place) -> PlaceVisit:
    """A member says they are in a walk-in place. Needs a package that allows it."""
    if place.gym_id != member.gym_id:
        raise InvalidDetails("gym", "other_gym")
    if not place.is_active:
        raise InvalidDetails("place", "not_open")
    access = access_for(member, place)
    if not access.allowed:
        raise NotAllowed(place, access.reason)
    recent = timezone.now() - timedelta(minutes=10)
    again = PlaceVisit.objects.for_gym(member.gym).filter(
        place=place, member=member, at__gte=recent
    )
    return again.first() or PlaceVisit.objects.create(gym=member.gym, place=place, member=member)


def people_in(place: Place, *, minutes: int = 90) -> int:
    """How many different members said they came in lately."""
    since = timezone.now() - timedelta(minutes=minutes)
    return (
        PlaceVisit.objects.for_gym(place.gym)
        .filter(place=place, at__gte=since)
        .values("member")
        .distinct()
        .count()
    )
