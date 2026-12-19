"""
Business rules for massage.

Three things make massage different from a class:

  * the type decides the length and the price, so picking the type decides
    everything else;
  * a slot belongs to one person, so two people can never hold the same time;
  * calling off late costs money, because the masseuse turned others away.

Who may do what: the owner sets the types and the rules; the desk books,
accepts and calls off; the masseuse writes her own notes, and only she reads
them.
"""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count, Max
from django.utils import timezone

from apps.audit import services as audit
from apps.classes.models import TrainerHours, TrainerProfile
from apps.corporate.models import Employee
from apps.corporate.services import agreed_price
from apps.gyms.models import Branch, Gym, Role, StaffAssignment
from apps.gyms.permissions import CHECK_IN_ROLES, FRONT_DESK_ROLES, OWNER_ONLY, require_role
from apps.massage.models import BookingStatus, MassageBooking, MassageRule, MassageType
from apps.members.models import Member, Service, SignUp, SignUpKind, SignUpStatus
from apps.members.services import InvalidDetails
from apps.people.models import Person

MAX_MINUTES = 240
MIN_MINUTES = 5
# How far ahead the desk may look for a free time.
DAYS_AHEAD = 30
# Free times are offered on the half hour, which is how people ask for them.
SLOT_STEP = 30


def _clean(value) -> str:
    return " ".join((value or "").split())


def _same_gym(by: StaffAssignment, record) -> None:
    if record.gym_id != by.gym_id:
        raise PermissionDenied("That record belongs to a different gym.")


# --- The types a gym offers --------------------------------------------------


def types_for(gym: Gym, *, active_only: bool = True):
    found = MassageType.objects.for_gym(gym).select_related("service")
    return found.filter(is_active=True) if active_only else found


def _check_commission(commission_rwf: int, price_rwf: int) -> None:
    """
    What the masseuse earns must be a sensible amount of what the gym charges.
    A gym may pay nothing extra, but it cannot promise more than the massage
    brings in.
    """
    if not isinstance(commission_rwf, int) or commission_rwf < 0:
        raise InvalidDetails("commission_rwf", "out_of_range")
    if commission_rwf > price_rwf:
        raise InvalidDetails("commission_rwf", "above_price")


@transaction.atomic
def create_type(
    *,
    by: StaffAssignment,
    name: str,
    minutes: int,
    price_rwf: int,
    commission_rwf: int = 0,
    what_to_expect: str = "",
) -> MassageType:
    """
    Add a kind of massage. Owner only.

    A massage type is also a service the gym sells, so one is created with the
    same name and price. That keeps the door price and the prices companies
    agree in their contracts in one place.
    """
    require_role(by, OWNER_ONLY)
    from apps.members import services as member_services

    name = _clean(name)
    if not name:
        raise InvalidDetails("name", "required")
    if MassageType.objects.for_gym(by.gym).filter(name__iexact=name).exists():
        raise InvalidDetails("name", "duplicate")
    if not isinstance(minutes, int) or not MIN_MINUTES <= minutes <= MAX_MINUTES:
        raise InvalidDetails("minutes", "out_of_range")
    _check_commission(commission_rwf, price_rwf)

    service = member_services.create_service(by=by, name=name, price_rwf=price_rwf)
    massage_type = MassageType.objects.create(
        gym=by.gym,
        name=name,
        minutes=minutes,
        service=service,
        commission_rwf=commission_rwf,
        what_to_expect=_clean(what_to_expect),
    )
    audit.record(
        action="massage.type_created",
        summary=f"Massage '{name}' added: {minutes} min, {price_rwf:,} RWF",
        gym=by.gym,
        actor=by.person,
        target=massage_type,
    )
    return massage_type


@transaction.atomic
def update_type(
    *,
    by: StaffAssignment,
    massage_type: MassageType,
    name: str,
    minutes: int,
    price_rwf: int,
    commission_rwf: int = 0,
    what_to_expect: str = "",
) -> MassageType:
    """Change a kind of massage. Owner only. Bookings already made keep their own copy."""
    require_role(by, OWNER_ONLY)
    _same_gym(by, massage_type)
    from apps.members import services as member_services

    name = _clean(name)
    if not name:
        raise InvalidDetails("name", "required")
    clash = (
        MassageType.objects.for_gym(by.gym).filter(name__iexact=name).exclude(pk=massage_type.pk)
    )
    if clash.exists():
        raise InvalidDetails("name", "duplicate")
    if not isinstance(minutes, int) or not MIN_MINUTES <= minutes <= MAX_MINUTES:
        raise InvalidDetails("minutes", "out_of_range")
    _check_commission(commission_rwf, price_rwf)

    member_services.update_service(
        by=by, service=massage_type.service, name=name, price_rwf=price_rwf
    )
    massage_type.name = name
    massage_type.minutes = minutes
    massage_type.commission_rwf = commission_rwf
    massage_type.what_to_expect = _clean(what_to_expect)
    massage_type.save()
    audit.record(
        action="massage.type_updated",
        summary=f"Massage '{name}' changed: {minutes} min, {price_rwf:,} RWF",
        gym=by.gym,
        actor=by.person,
        target=massage_type,
    )
    return massage_type


@transaction.atomic
def set_type_active(*, by: StaffAssignment, massage_type: MassageType, active: bool) -> MassageType:
    """Stop offering a massage, or offer it again. Owner only."""
    require_role(by, OWNER_ONLY)
    _same_gym(by, massage_type)
    from apps.members import services as member_services

    if massage_type.is_active == active:
        return massage_type
    massage_type.is_active = active
    massage_type.save(update_fields=["is_active"])
    member_services.set_service_active(by=by, service=massage_type.service, active=active)
    audit.record(
        action="massage.type_restored" if active else "massage.type_stopped",
        summary=(
            f"Massage '{massage_type.name}' is "
            + ("offered again" if active else "no longer offered")
        ),
        gym=by.gym,
        actor=by.person,
        target=massage_type,
    )
    return massage_type


# --- How this gym runs its bookings ------------------------------------------


# How long after one massage somebody is due another, when they have only
# ever had one and so have no rhythm of their own yet.
DUE_WEEKS = 4


def rules_for(gym: Gym) -> MassageRule:
    rule = MassageRule.objects.for_gym(gym).first()
    return rule or MassageRule(gym=gym)


@transaction.atomic
def set_rules(
    *,
    by: StaffAssignment,
    cut_off_minutes: int,
    gap_minutes: int,
    reminder_minutes: int,
    due_weeks: int = DUE_WEEKS,
) -> MassageRule:
    """Set the cut-off, the gap, the reminder and the due number. Owner only."""
    require_role(by, OWNER_ONLY)
    for field, value, top in (
        ("cut_off_minutes", cut_off_minutes, 24 * 60),
        ("gap_minutes", gap_minutes, 120),
        ("reminder_minutes", reminder_minutes, 120),
        ("due_weeks", due_weeks, 52),
    ):
        if not isinstance(value, int) or not 0 <= value <= top:
            raise InvalidDetails(field, "out_of_range")

    rule, _made = MassageRule.objects.get_or_create(gym=by.gym)
    rule.cut_off_minutes = cut_off_minutes
    rule.gap_minutes = gap_minutes
    rule.reminder_minutes = reminder_minutes
    rule.due_weeks = due_weeks
    rule.updated_by = by.person
    rule.save()
    audit.record(
        action="massage.rules_set",
        summary=(
            f"Massage rules: called off up to {cut_off_minutes} min before, "
            f"{gap_minutes} min between massages"
        ),
        gym=by.gym,
        actor=by.person,
        target=rule,
    )
    return rule


# --- Who gives massages ------------------------------------------------------


def masseuses_for(gym: Gym, branch: Branch | None = None):
    found = (
        TrainerProfile.objects.for_gym(gym)
        .filter(gives_massages=True, staff__is_active=True)
        .select_related("staff__person")
    )
    if branch is not None:
        found = found.filter(hours__branch=branch).distinct()
    return found.order_by("staff__person__full_name")


def _working_windows(masseuse: TrainerProfile, branch: Branch, day: date):
    """When this masseuse is at this branch on this day, as (start, end) times."""
    hours = TrainerHours.objects.for_gym(masseuse.gym).filter(
        trainer=masseuse, branch=branch, weekday=day.weekday()
    )
    return [(row.starts_at, row.ends_at) for row in hours.order_by("starts_at")]


def _taken(gym: Gym, branch: Branch, day: date, gap: int, ignore: SignUp | None = None):
    """
    Busy stretches per masseuse on a day, each widened by the gap between massages.

    A massage somebody asked for on their phone holds its time until reception
    accepts them or takes them off the list, so two people cannot be promised
    the same hour. `ignore` is the sign-up being accepted: it must not block itself.
    """
    busy: dict[int, list[tuple[datetime, datetime]]] = {}
    waiting = SignUp.objects.for_gym(gym).filter(
        kind=SignUpKind.MASSAGE, status=SignUpStatus.WAITING, branch=branch, held_on=day
    )
    if ignore is not None:
        waiting = waiting.exclude(pk=ignore.pk)
    if waiting:
        masseuses = {
            m.public_id: m.pk
            for m in TrainerProfile.objects.for_gym(gym).filter(gives_massages=True)
        }
        lengths = {t.public_id: t.minutes for t in MassageType.objects.for_gym(gym)}
        for hold in waiting:
            who, minutes = masseuses.get(hold.who_ref), lengths.get(hold.what_ref)
            if who is None or minutes is None:
                continue
            start = datetime.combine(day, hold.starts_at)
            busy.setdefault(who, []).append((start, start + timedelta(minutes=minutes + gap)))
    booked = MassageBooking.objects.for_gym(gym).filter(
        branch=branch,
        held_on=day,
        status__in=(BookingStatus.ACCEPTED, BookingStatus.DONE, BookingStatus.NO_SHOW),
    )
    for booking in booked:
        start = datetime.combine(day, booking.starts_at)
        finish = start + timedelta(minutes=booking.minutes + gap)
        busy.setdefault(booking.masseuse_id, []).append((start, finish))
    return busy


@dataclass(frozen=True)
class FreeSlot:
    """A time somebody could be booked into, and who would give the massage."""

    at: time
    masseuse: TrainerProfile

    @property
    def label(self) -> str:
        return f"{self.at:%H:%M}"


def free_slots(
    gym: Gym,
    *,
    branch: Branch,
    massage_type: MassageType,
    day: date,
    masseuse: TrainerProfile | None = None,
    ignore_signup: SignUp | None = None,
) -> list[FreeSlot]:
    """
    The times somebody can still be booked in on a day.

    A time is offered while at least one masseuse is free for the whole length
    of the massage, inside her working hours, with the gym's gap kept after the
    massage before her. Times already gone today are not offered.
    """
    rule = rules_for(gym)
    busy = _taken(gym, branch, day, rule.gap_minutes, ignore_signup)
    now = timezone.localtime()
    candidates = [masseuse] if masseuse is not None else list(masseuses_for(gym, branch))

    found: dict[time, TrainerProfile] = {}
    for person in candidates:
        if person is None or person.gym_id != gym.pk:
            continue
        for window_start, window_end in _working_windows(person, branch, day):
            at = datetime.combine(day, window_start)
            closes = datetime.combine(day, window_end)
            while at + timedelta(minutes=massage_type.minutes) <= closes:
                finish = at + timedelta(minutes=massage_type.minutes)
                clear = all(
                    finish <= taken_from or at >= taken_to
                    for taken_from, taken_to in busy.get(person.pk, ())
                )
                not_past = day > now.date() or at.time() > now.time()
                if clear and not_past and at.time() not in found:
                    found[at.time()] = person
                at += timedelta(minutes=SLOT_STEP)

    return [FreeSlot(at=at, masseuse=found[at]) for at in sorted(found)]


def nearest_free(
    gym: Gym, *, branch: Branch, massage_type: MassageType, day: date, wanted: time, count: int = 3
) -> list[FreeSlot]:
    """The free times closest to one that has gone, so the desk can offer another."""
    slots = free_slots(gym, branch=branch, massage_type=massage_type, day=day)
    wanted_minutes = wanted.hour * 60 + wanted.minute
    by_distance = sorted(
        slots, key=lambda slot: abs(slot.at.hour * 60 + slot.at.minute - wanted_minutes)
    )
    return by_distance[:count]


# --- Booking -----------------------------------------------------------------


def _price_for(gym: Gym, massage_type: MassageType, branch: Branch, employee: Employee | None):
    """
    What this massage will cost, and who pays.

    A company employee is charged the price their company agreed for this
    massage. If the contract does not cover it, the company does not pay and
    the employee pays the door price themselves.
    """
    if employee is not None:
        agreed = agreed_price(gym, employee.company, massage_type.service, branch)
        if agreed is not None:
            return agreed, employee.company.name
        return massage_type.price_rwf, ""
    return massage_type.price_rwf, ""


def _check_slot(
    gym: Gym,
    *,
    branch: Branch,
    massage_type: MassageType,
    masseuse: TrainerProfile,
    day: date,
    at: time,
    ignore_signup: SignUp | None = None,
) -> None:
    offered = free_slots(
        gym,
        branch=branch,
        massage_type=massage_type,
        day=day,
        masseuse=masseuse,
        ignore_signup=ignore_signup,
    )
    if not any(slot.at == at for slot in offered):
        raise InvalidDetails("starts_at", "taken")


@transaction.atomic
def book(
    *,
    by: StaffAssignment,
    massage_type: MassageType,
    masseuse: TrainerProfile,
    branch: Branch,
    day: date,
    at: time,
    person: Person,
    member: Member | None = None,
    employee: Employee | None = None,
    accepted: bool = True,
    ignore_signup: SignUp | None = None,
) -> MassageBooking:
    """
    Put somebody in a slot. Front-desk roles.

    `accepted=False` records a request the gym has not answered yet: it does
    not hold the time, and somebody else may still take it.
    """
    require_role(by, FRONT_DESK_ROLES)
    _same_gym(by, massage_type)
    _same_gym(by, branch)
    _same_gym(by, masseuse)
    if not massage_type.is_active:
        raise InvalidDetails("massage_type", "not_offered")
    if not masseuse.gives_massages:
        raise InvalidDetails("masseuse", "does_not_give_massages")

    today = timezone.localdate()
    if not isinstance(day, date) or not today <= day <= today + timedelta(days=DAYS_AHEAD):
        raise InvalidDetails("held_on", "out_of_range")
    if accepted:
        _check_slot(
            by.gym,
            branch=branch,
            massage_type=massage_type,
            masseuse=masseuse,
            day=day,
            at=at,
            ignore_signup=ignore_signup,
        )

    price, paid_by = _price_for(by.gym, massage_type, branch, employee)
    booking = MassageBooking.objects.create(
        gym=by.gym,
        massage_type=massage_type,
        type_name=massage_type.name,
        minutes=massage_type.minutes,
        price_rwf=price,
        commission_rwf=massage_type.commission_rwf,
        masseuse=masseuse,
        branch=branch,
        person=person,
        member=member,
        employee=employee,
        paid_by=paid_by,
        held_on=day,
        starts_at=at,
        status=BookingStatus.ACCEPTED if accepted else BookingStatus.REQUESTED,
        asked_by=by.person,
        decided_at=timezone.now() if accepted else None,
        decided_by=by.person if accepted else None,
    )
    audit.record(
        action="massage.booked" if accepted else "massage.requested",
        summary=(
            f"{person.full_name}: {massage_type.name} with "
            f"{masseuse.staff.person.full_name} on {day:%d %b} at {at:%H:%M}"
        ),
        gym=by.gym,
        actor=by.person,
        target=booking,
    )
    return booking


def _may_answer(by: StaffAssignment, booking: MassageBooking) -> None:
    """
    Who may say yes or no to a request: the desk and managers, as before, and
    the masseuse it was asked of. She is the one who knows whether she can
    take it, and the desk keeps its say so nothing waits while she is working.
    """
    if by.role == Role.TRAINER:
        hers = (
            TrainerProfile.objects.for_gym(by.gym).filter(staff=by, pk=booking.masseuse_id).exists()
        )
        if not hers:
            raise PermissionDenied("That request was not asked of you.")
        return
    require_role(by, FRONT_DESK_ROLES)


@transaction.atomic
def accept(*, by: StaffAssignment, booking: MassageBooking) -> MassageBooking:
    """Say yes to a request. The slot is held from this moment.

    The desk, a manager, or the masseuse it was asked of.
    """
    _same_gym(by, booking)
    _may_answer(by, booking)
    if booking.status != BookingStatus.REQUESTED:
        raise InvalidDetails("booking", "already_decided")
    _check_slot(
        by.gym,
        branch=booking.branch,
        massage_type=booking.massage_type,
        masseuse=booking.masseuse,
        day=booking.held_on,
        at=booking.starts_at,
    )
    booking.status = BookingStatus.ACCEPTED
    booking.decided_at, booking.decided_by = timezone.now(), by.person
    booking.save(update_fields=["status", "decided_at", "decided_by"])
    audit.record(
        action="massage.accepted",
        summary=f"{booking.who}: {booking.type_name} on {booking.held_on:%d %b} accepted",
        gym=by.gym,
        actor=by.person,
        target=booking,
    )
    return booking


@transaction.atomic
def decline(*, by: StaffAssignment, booking: MassageBooking, reason: str) -> MassageBooking:
    """Say no to a request, with a reason the person can be told.

    The desk, a manager, or the masseuse it was asked of.
    """
    _same_gym(by, booking)
    _may_answer(by, booking)
    reason = _clean(reason)
    if not reason:
        raise InvalidDetails("reason", "required")
    if booking.status != BookingStatus.REQUESTED:
        raise InvalidDetails("booking", "already_decided")
    booking.status = BookingStatus.DECLINED
    booking.decided_at, booking.decided_by = timezone.now(), by.person
    booking.cancel_reason = reason[:200]
    booking.save(update_fields=["status", "decided_at", "decided_by", "cancel_reason"])
    audit.record(
        action="massage.declined",
        summary=f"{booking.who}: {booking.type_name} on {booking.held_on:%d %b} declined",
        gym=by.gym,
        actor=by.person,
        target=booking,
        details={"reason": reason},
    )
    return booking


def too_late_to_cancel(booking: MassageBooking, *, now=None) -> bool:
    """Whether the slot is now held for good, so calling it off still costs."""
    rule = rules_for(booking.gym)
    now = now or timezone.localtime()
    starts = timezone.make_aware(datetime.combine(booking.held_on, booking.starts_at))
    return now > starts - timedelta(minutes=rule.cut_off_minutes)


@transaction.atomic
def cancel(*, by: StaffAssignment, booking: MassageBooking, reason: str) -> MassageBooking:
    """
    Call a massage off. Front-desk roles.

    Up to the cut-off this costs nothing. After it the slot stays charged,
    because the masseuse held the time and turned other people away.
    """
    require_role(by, FRONT_DESK_ROLES)
    _same_gym(by, booking)
    reason = _clean(reason)
    if not reason:
        raise InvalidDetails("reason", "required")
    if booking.status not in (BookingStatus.REQUESTED, BookingStatus.ACCEPTED):
        raise InvalidDetails("booking", "already_decided")

    late = booking.status == BookingStatus.ACCEPTED and too_late_to_cancel(booking)
    booking.status = BookingStatus.NO_SHOW if late else BookingStatus.CANCELLED
    booking.cancelled_at, booking.cancelled_by = timezone.now(), by.person
    booking.cancel_reason = reason[:200]
    booking.charged_anyway = late
    booking.save(
        update_fields=["status", "cancelled_at", "cancelled_by", "cancel_reason", "charged_anyway"]
    )
    audit.record(
        action="massage.cancelled",
        summary=(
            f"{booking.who}: {booking.type_name} on {booking.held_on:%d %b} called off"
            + (" after the cut-off, so it is still charged" if late else "")
        ),
        gym=by.gym,
        actor=by.person,
        target=booking,
        details={"reason": reason, "charged": late},
    )
    return booking


@transaction.atomic
def mark_done(*, by: StaffAssignment, booking: MassageBooking) -> MassageBooking:
    """Say the massage happened. The desk or the masseuse."""
    require_role(by, CHECK_IN_ROLES)
    _same_gym(by, booking)
    if booking.status != BookingStatus.ACCEPTED:
        raise InvalidDetails("booking", "not_booked")
    booking.status = BookingStatus.DONE
    booking.save(update_fields=["status"])
    return booking


@transaction.atomic
def write_note(*, by: StaffAssignment, booking: MassageBooking, note: str) -> MassageBooking:
    """
    The masseuse writes her own note about the person, for next time.

    Only the masseuse who gave the massage may write or read it. It is not
    shown to the desk, the owner or the company: it is about somebody's body.
    """
    _same_gym(by, booking)
    if booking.masseuse.staff_id != by.pk:
        raise PermissionDenied("Only the masseuse who gave the massage may write the note.")
    booking.note = _clean(note)[:300]
    booking.note_at = timezone.now() if booking.note else None
    booking.save(update_fields=["note", "note_at"])
    return booking


# --- Lists -------------------------------------------------------------------


def waiting_for_the_gym(gym: Gym, branch: Branch | None = None):
    """Requests nobody has answered yet, soonest first."""
    found = (
        MassageBooking.objects.for_gym(gym)
        .filter(status=BookingStatus.REQUESTED, held_on__gte=timezone.localdate())
        .select_related("person", "masseuse__staff__person", "branch")
    )
    if branch is not None:
        found = found.filter(branch=branch)
    return found.order_by("held_on", "starts_at")


def diary(gym: Gym, *, branch: Branch, day: date):
    """Every booking at a branch on a day, for the desk's grid."""
    return (
        MassageBooking.objects.for_gym(gym)
        .filter(branch=branch, held_on=day)
        .exclude(status__in=(BookingStatus.DECLINED, BookingStatus.CANCELLED))
        .select_related("person", "masseuse__staff__person", "massage_type")
        .order_by("starts_at")
    )


def day_for(masseuse: TrainerProfile, day: date):
    """One masseuse's bookings on a day, in time order. Her own page."""
    return (
        MassageBooking.objects.for_gym(masseuse.gym)
        .filter(masseuse=masseuse, held_on=day)
        .exclude(status__in=(BookingStatus.DECLINED, BookingStatus.CANCELLED))
        .select_related("person", "branch")
        .order_by("starts_at")
    )


def starting_soon(gym: Gym, *, within_minutes: int | None = None):
    """
    Massages about to start, so the desk can remind the masseuse and the client.

    The system sends nothing itself: the desk presses a button that opens
    WhatsApp or a text message with the words already written.
    """
    rule = rules_for(gym)
    minutes = rule.reminder_minutes if within_minutes is None else within_minutes
    now = timezone.localtime()
    today = now.date()
    until = (now + timedelta(minutes=minutes)).time()
    return (
        MassageBooking.objects.for_gym(gym)
        .filter(
            held_on=today,
            status=BookingStatus.ACCEPTED,
            starts_at__gte=now.time(),
            starts_at__lte=until,
        )
        .select_related("person", "masseuse__staff__person")
        .order_by("starts_at")
    )


def count_for(gym: Gym, masseuse: TrainerProfile, *, since: date) -> int:
    return (
        MassageBooking.objects.for_gym(gym)
        .filter(masseuse=masseuse, held_on__gte=since, status=BookingStatus.DONE)
        .count()
    )


def service_of(massage_type: MassageType) -> Service:
    return massage_type.service


# --- Clients who have stopped coming ------------------------------------------

# How long a gap has to be before the masseuse is shown a name. Six weeks: long
# enough that a regular has clearly stopped, short enough to win them back.
LAPSED_WEEKS = 6

# A short list is a list somebody acts on. A long one is a list nobody reads.
LAPSED_MOST = 10


@dataclass(frozen=True)
class LapsedClient:
    """Somebody this masseuse used to see, who has not been back."""

    person: Person
    last_seen: date
    type_name: str
    times: int

    @property
    def full_name(self) -> str:
        return self.person.full_name

    @property
    def phone(self) -> str:
        return self.person.phone

    @property
    def weeks_away(self) -> int:
        return (timezone.localdate() - self.last_seen).days // 7


def lapsed_clients(masseuse: TrainerProfile, *, weeks: int = LAPSED_WEEKS) -> list[LapsedClient]:
    """
    People this masseuse has massaged who have not been back for a while,
    longest away first.

    Only her own clients, and only massages that actually happened: somebody
    who booked once and called off was never her client. A client who has a
    massage booked already is left out, because she is about to see them.
    """
    today = timezone.localdate()
    cutoff = today - timedelta(weeks=weeks)
    been = (
        MassageBooking.objects.for_gym(masseuse.gym)
        .filter(masseuse=masseuse, status=BookingStatus.DONE, held_on__lte=today)
        .values("person")
        .annotate(last_seen=Max("held_on"), times=Count("id"))
        .filter(last_seen__lte=cutoff)
        .order_by("last_seen")
    )
    coming = set(
        MassageBooking.objects.for_gym(masseuse.gym)
        .filter(masseuse=masseuse, held_on__gt=today)
        .exclude(status__in=(BookingStatus.DECLINED, BookingStatus.CANCELLED))
        .values_list("person_id", flat=True)
    )
    rows = [row for row in been if row["person"] not in coming][:LAPSED_MOST]
    people = Person.objects.in_bulk([row["person"] for row in rows])
    last_type = {
        booking.person_id: booking.type_name
        for booking in MassageBooking.objects.for_gym(masseuse.gym)
        .filter(masseuse=masseuse, person_id__in=people, status=BookingStatus.DONE)
        .order_by("held_on")
    }
    return [
        LapsedClient(
            person=people[row["person"]],
            last_seen=row["last_seen"],
            type_name=last_type.get(row["person"], ""),
            times=row["times"],
        )
        for row in rows
        if row["person"] in people
    ]


def come_back_message(gym: Gym, client: LapsedClient) -> str:
    """What the masseuse sends. She sends it herself, from her own phone."""
    return (
        f"Hello {client.full_name.split()[0]}, it's {gym.name}. "
        f"It has been a while since your last {client.type_name or 'massage'}. "
        "Would you like me to book you a time this week?"
    )


# --- What a masseuse sees of her own work ------------------------------------
#
# A massage is a rhythm, not a one-off. Somebody who books every fortnight and
# is three weeks late has gone, and nobody at the desk will notice. She will.
#
# Two massages counts as a regular here, not three: a person who comes back a
# second time has decided they like her, and the second booking is the one the
# whole business rests on.

BACK_AGAIN = 2
HISTORY_DAYS = 540
# A short list is a list somebody acts on.
DUE_MOST = 15


@dataclass
class Client:
    """One of a masseuse's clients, and what she needs to act on."""

    person: Person
    member: Member | None
    massages: int
    first_on: date
    last_on: date
    type_name: str
    note: str
    rhythm_days: int | None
    due_on: date
    booked_next: date | None = None

    @property
    def full_name(self) -> str:
        return self.person.full_name

    @property
    def phone(self) -> str:
        return self.person.phone

    @property
    def days_since(self) -> int:
        return (timezone.localdate() - self.last_on).days

    @property
    def days_over(self) -> int:
        """How many days past due. Negative means not due yet."""
        return (timezone.localdate() - self.due_on).days

    @property
    def is_due(self) -> bool:
        return self.booked_next is None and self.days_over >= 0

    @property
    def knows_their_rhythm(self) -> bool:
        return self.rhythm_days is not None

    @property
    def came_back(self) -> bool:
        return self.massages >= BACK_AGAIN


def _rhythm(days: list[date]) -> int | None:
    """
    How often this person comes, in days, from the gaps between their own
    massages. None until they have been twice, because one visit says nothing.
    """
    if len(days) < BACK_AGAIN:
        return None
    gaps = [(later - earlier).days for earlier, later in zip(days, days[1:], strict=False)]
    gaps = [gap for gap in gaps if gap > 0]
    return round(sum(gaps) / len(gaps)) if gaps else None


def my_clients(masseuse: TrainerProfile, today: date | None = None) -> list[Client]:
    """
    Everybody this masseuse has actually massaged, soonest due first.

    Only massages that happened: somebody who booked once and called off was
    never her client. Her own note about each person comes with them, because
    remembering the shoulder is half of why they come back.
    """
    today = today or timezone.localdate()
    since = today - timedelta(days=HISTORY_DAYS)
    done = list(
        MassageBooking.objects.for_gym(masseuse.gym)
        .filter(
            masseuse=masseuse,
            status=BookingStatus.DONE,
            held_on__range=(since, today),
        )
        .select_related("person", "member")
        .order_by("held_on", "starts_at")
    )
    if not done:
        return []

    weeks = rules_for(masseuse.gym).due_weeks
    booked = {}
    for booking in (
        MassageBooking.objects.for_gym(masseuse.gym)
        .filter(masseuse=masseuse, held_on__gt=today)
        .exclude(status__in=(BookingStatus.DECLINED, BookingStatus.CANCELLED))
        .order_by("held_on")
    ):
        booked.setdefault(booking.person_id, booking.held_on)

    seen: dict[int, dict] = {}
    for booking in done:
        row = seen.setdefault(
            booking.person_id,
            {"person": booking.person, "member": booking.member, "days": [], "note": ""},
        )
        row["days"].append(booking.held_on)
        row["type_name"] = booking.type_name
        if booking.note:
            row["note"] = booking.note

    clients = []
    for person_id, row in seen.items():
        days = row["days"]
        rhythm = _rhythm(days)
        # Their own rhythm once we know it; the gym's number until then.
        wait = rhythm if rhythm is not None else weeks * 7
        clients.append(
            Client(
                person=row["person"],
                member=row["member"],
                massages=len(days),
                first_on=days[0],
                last_on=days[-1],
                type_name=row.get("type_name", ""),
                note=row["note"],
                rhythm_days=rhythm,
                due_on=days[-1] + timedelta(days=wait),
                booked_next=booked.get(person_id),
            )
        )
    clients.sort(key=lambda client: (client.booked_next is not None, client.due_on))
    return clients


def due_now(masseuse: TrainerProfile, today: date | None = None) -> list[Client]:
    """Her clients who are past due and have nothing booked, longest first."""
    due = [client for client in my_clients(masseuse, today) if client.is_due]
    due.sort(key=lambda client: client.days_over, reverse=True)
    return due[:DUE_MOST]


def come_back_text(gym: Gym, client: Client) -> str:
    """
    The words she sends, from her own phone. The system sends nothing.
    """
    first = client.full_name.split()[0]
    what = client.type_name or "massage"
    if client.knows_their_rhythm:
        return (
            f"Hello {first}, it's {gym.name}. You are about due for your {what}. "
            "Shall I keep a time for you this week?"
        )
    return (
        f"Hello {first}, it's {gym.name}. It has been a while since your {what}. "
        "Would you like me to book you a time this week?"
    )


def my_numbers(masseuse: TrainerProfile, start: date, end: date) -> dict:
    """
    Her own figures for a stretch of days: work done, people, and what she
    earned by the gym's own rate.

    "Came back" is the number that matters: a massage client who returns is
    worth more to the gym than any advertisement.
    """
    end = min(end, timezone.localdate())
    done = list(
        MassageBooking.objects.for_gym(masseuse.gym)
        .filter(masseuse=masseuse, status=BookingStatus.DONE, held_on__range=(start, end))
        .values_list("person_id", "commission_rwf", "price_rwf")
    )
    no_show = (
        MassageBooking.objects.for_gym(masseuse.gym)
        .filter(masseuse=masseuse, status=BookingStatus.NO_SHOW, held_on__range=(start, end))
        .count()
    )
    clients = my_clients(masseuse, end)
    in_window = [client for client in clients if client.person.pk in {row[0] for row in done}]
    return {
        "massages": len(done),
        "people": len({row[0] for row in done}),
        "came_back": sum(1 for client in in_window if client.came_back),
        "new_people": sum(1 for client in in_window if client.first_on >= start),
        "earned_rwf": sum(row[1] for row in done),
        "brought_in_rwf": sum(row[2] for row in done),
        "no_show": no_show,
        "due": len([client for client in clients if client.is_due]),
    }


def requests_for(masseuse: TrainerProfile):
    """Massages somebody has asked her for, that nobody has answered yet."""
    return (
        MassageBooking.objects.for_gym(masseuse.gym)
        .filter(masseuse=masseuse, status=BookingStatus.REQUESTED)
        .filter(held_on__gte=timezone.localdate())
        .select_related("person", "branch")
        .order_by("held_on", "starts_at")
    )


def gaps_for(masseuse: TrainerProfile, day: date) -> list[FreeSlot]:
    """
    The times she is free on a day and nobody has them, for every massage she
    gives. Her empty hours are the gym's cheapest way to make money.
    """
    free: dict[time, FreeSlot] = {}
    for massage_type in types_for(masseuse.gym):
        for branch in {hours.branch for hours in masseuse.hours.select_related("branch")}:
            for slot in free_slots(
                masseuse.gym,
                branch=branch,
                massage_type=massage_type,
                day=day,
                masseuse=masseuse,
            ):
                free.setdefault(slot.at, slot)
    return [free[at] for at in sorted(free)]


def refuse_if_massages_booked(profile, gives_massages: bool) -> None:
    """
    A massage therapist with massages still in her diary cannot be turned
    back into a trainer: a trainer may not give massages, so those bookings
    would be left with nobody able to take them.

    Registered with the classes module when the application starts.
    """
    if profile is None or gives_massages or not profile.gives_massages:
        return
    booked = (
        MassageBooking.objects.for_gym(profile.gym)
        .filter(masseuse=profile, held_on__gte=timezone.localdate())
        .exclude(status__in=(BookingStatus.DECLINED, BookingStatus.CANCELLED))
        .exists()
    )
    if booked:
        raise InvalidDetails("gives_massages", "still_massaging")


# --- A member asks for a massage from their own page ---------------------------


@transaction.atomic
def sign_up_for(
    gym: Gym,
    *,
    massage_type: MassageType,
    branch: Branch,
    day: date,
    at: time,
    full_name: str,
    phone: str,
    pay_method: str = "",
    gender: str = "",
    date_of_birth: date | None = None,
    parent_consent: bool = False,
    invited_by: Member | None = None,
) -> SignUp:
    """
    Somebody on the gym's public page picks a massage and a time and signs up.

    The time is held for them straight away (first to ask keeps it) and the
    desk sees them waiting. If they never come, reception takes them off the
    list and the time is free again. Nobody is charged until reception accepts.
    """
    from apps.members.services import Reserved, create_signup

    for thing in (massage_type, branch):
        if thing.gym_id != gym.pk:
            raise InvalidDetails("gym", "other_gym")
    if not massage_type.is_active:
        raise InvalidDetails("massage_type", "not_offered")
    today = timezone.localdate()
    if not isinstance(day, date) or not today <= day <= today + timedelta(days=DAYS_AHEAD):
        raise InvalidDetails("held_on", "out_of_range")
    chosen = next(
        (
            slot
            for slot in free_slots(gym, branch=branch, massage_type=massage_type, day=day)
            if slot.at == at
        ),
        None,
    )
    if chosen is None:
        raise InvalidDetails("starts_at", "taken")
    service = service_of(massage_type)
    signup = create_signup(
        gym,
        full_name=full_name,
        phone=phone,
        reserved=Reserved(
            kind=SignUpKind.MASSAGE,
            label=f"{massage_type.name}, {day:%a %d %b} at {at:%H:%M}",
            price_rwf=massage_type.price_rwf,
            service=service,
            what_ref=massage_type.public_id,
            who_ref=chosen.masseuse.public_id,
            held_on=day,
            starts_at=at,
        ),
        branch=branch,
        gender=gender,
        date_of_birth=date_of_birth,
        parent_consent=parent_consent,
        pay_method=pay_method,
        invited_by=invited_by,
    )
    return signup


def request_as_member(
    *,
    member: Member,
    massage_type: MassageType,
    masseuse: TrainerProfile,
    branch: Branch,
    day: date,
    at: time,
) -> MassageBooking:
    """
    A member asks for a massage. Nothing is held until the gym says yes, exactly
    like a request taken at the desk; the time must still be free when asked.
    """
    for thing in (massage_type, branch, masseuse):
        if thing.gym_id != member.gym_id:
            raise InvalidDetails("gym", "other_gym")
    if not massage_type.is_active:
        raise InvalidDetails("massage_type", "not_offered")
    if not masseuse.gives_massages:
        raise InvalidDetails("masseuse", "does_not_give_massages")
    today = timezone.localdate()
    if not isinstance(day, date) or not today <= day <= today + timedelta(days=DAYS_AHEAD):
        raise InvalidDetails("held_on", "out_of_range")
    _check_slot(
        member.gym, branch=branch, massage_type=massage_type, masseuse=masseuse, day=day, at=at
    )
    already = MassageBooking.objects.for_gym(member.gym).filter(
        member=member,
        held_on=day,
        starts_at=at,
        status__in=[BookingStatus.REQUESTED, BookingStatus.ACCEPTED],
    )
    if already.exists():
        raise InvalidDetails("held_on", "already_booked")
    price, paid_by = _price_for(member.gym, massage_type, branch, None)
    booking = MassageBooking.objects.create(
        gym=member.gym,
        massage_type=massage_type,
        type_name=massage_type.name,
        minutes=massage_type.minutes,
        price_rwf=price,
        commission_rwf=massage_type.commission_rwf,
        masseuse=masseuse,
        branch=branch,
        person=member.person,
        member=member,
        paid_by=paid_by,
        held_on=day,
        starts_at=at,
        status=BookingStatus.REQUESTED,
        asked_by=member.person,
    )
    audit.record(
        action="massage.requested",
        summary=(
            f"{member.person.full_name} asked for {massage_type.name} with "
            f"{masseuse.staff.person.full_name} on {day:%d %b} at {at:%H:%M}"
        ),
        gym=member.gym,
        actor=member.person,
        target=booking,
    )
    return booking


def requests_of(member: Member):
    """A member's massages that are coming up (asked for or accepted)."""
    return (
        MassageBooking.objects.for_gym(member.gym)
        .filter(
            member=member,
            held_on__gte=timezone.localdate(),
            status__in=[BookingStatus.REQUESTED, BookingStatus.ACCEPTED],
        )
        .select_related("masseuse__staff__person")
        .order_by("held_on", "starts_at")
    )
