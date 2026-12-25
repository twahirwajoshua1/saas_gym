"""
Classes, trainers and bookings: all the rules in one place.

The screens only collect what a person typed and show what these functions
return. Who may do what is decided here, by role, exactly as in the other
modules.
"""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from urllib.parse import urlparse

from django.db import transaction
from django.db.models import Avg, Count, Q
from django.utils import timezone

from apps.attendance import services as attendance
from apps.audit import services as audit
from apps.classes.models import (
    WEEKDAY_NAMES,
    Booking,
    ClassCoach,
    ClassSession,
    ClassType,
    PersonalSession,
    Review,
    TrainerHours,
    TrainerProfile,
)
from apps.gyms.models import Branch, Gym, Role, StaffAssignment
from apps.gyms.permissions import FRONT_DESK_ROLES, MANAGER_ROLES, require_role
from apps.members import services as members
from apps.members.models import Member, Service, SignUp, SignUpKind, SignUpStatus
from apps.members.services import InvalidDetails

# How far ahead a gym may put classes on the timetable in one go.
MAX_REPEAT_WEEKS = 12
# How long before a class starts a member may still take or give up a place.
CLOSES_MINUTES = 30


def _same_gym(by: StaffAssignment, thing) -> None:
    if thing.gym_id != by.gym_id:
        raise InvalidDetails("gym", "different_gym")


def starts(session) -> datetime:
    """The moment a class or personal session starts, in Kigali time."""
    return timezone.make_aware(datetime.combine(session.held_on, session.starts_at))


# --- Trainers ---------------------------------------------------------------


def list_trainers(gym: Gym, listed_only: bool = True):
    """
    The people who train members. A massage therapist is not one of them and
    is never offered for a class or a one-to-one session.
    """
    return _pages(gym, listed_only).filter(gives_massages=False)


def list_therapists(gym: Gym, listed_only: bool = True):
    """The people who give massages. They take no classes and no training."""
    return _pages(gym, listed_only).filter(gives_massages=True)


def list_team(gym: Gym, listed_only: bool = True):
    """Everybody with a page, trainers and therapists together."""
    return _pages(gym, listed_only)


def _pages(gym: Gym, listed_only: bool):
    pages = TrainerProfile.objects.for_gym(gym).select_related("staff__person")
    if listed_only:
        pages = pages.filter(is_listed=True, staff__is_active=True)
    return pages.order_by("staff__person__full_name")


# Work a trainer may be holding that this module knows nothing about. The
# massage diary is one: it sits above this module and may not be imported
# from here, so it adds its own check when the application starts.
_TRADE_GUARDS: list = []


def add_trade_guard(check) -> None:
    """
    Register a check run before somebody's trade is changed.

    Called with the person's page as it stands (None if they have none yet)
    and whether they are about to become a massage therapist. A check that
    objects raises `InvalidDetails`.
    """
    _TRADE_GUARDS.append(check)


def _refuse_if_training(gym: Gym, staff: StaffAssignment) -> None:
    """
    A person cannot be turned into a massage therapist while training still
    has their name on it: somebody must take those classes and sessions.
    """
    today = timezone.localdate()
    teaching = (
        ClassSession.objects.for_gym(gym)
        .filter(trainer__staff=staff, cancelled_at__isnull=True, held_on__gte=today)
        .exists()
    )
    if teaching:
        raise InvalidDetails("gives_massages", "still_teaching")
    training = (
        PersonalSession.objects.for_gym(gym)
        .filter(trainer__staff=staff, cancelled_at__isnull=True, held_on__gte=today)
        .exists()
    )
    if training:
        raise InvalidDetails("gives_massages", "still_training")


@transaction.atomic
def save_trainer(
    *,
    by: StaffAssignment,
    staff: StaffAssignment,
    headline: str = "",
    about: str = "",
    takes_personal_sessions: bool = True,
    gives_massages: bool = False,
    is_listed: bool = True,
) -> TrainerProfile:
    """
    Write what members see about a trainer: a headline, a few words, whether
    they give massages.

    The trainer themselves, or anybody who works the desk. The desk hears
    about a new trainer first, and a trainer's page gives nobody access to
    anything: a login stays the owner's to grant.
    """
    if by.pk != staff.pk:
        require_role(by, FRONT_DESK_ROLES)
    _same_gym(by, staff)
    if staff.role != Role.TRAINER:
        raise InvalidDetails("staff", "not_a_trainer")
    current = TrainerProfile.objects.for_gym(by.gym).filter(staff=staff).first()
    if gives_massages:
        # Giving massages and training people are two trades, not one job.
        # A therapist takes no classes and no one-to-one training, so saying
        # she does both is a mistake, not a choice.
        takes_personal_sessions = False
        _refuse_if_training(by.gym, staff)
    for check in _TRADE_GUARDS:
        check(current, gives_massages)
    profile, _created = TrainerProfile.objects.update_or_create(
        gym=by.gym,
        staff=staff,
        defaults={
            "headline": headline.strip(),
            "about": about.strip(),
            "takes_personal_sessions": takes_personal_sessions,
            "gives_massages": gives_massages,
            "is_listed": is_listed,
        },
    )
    audit.record(
        action="class.trainer_saved",
        summary=f"{profile.full_name}'s trainer page was updated",
        gym=by.gym,
        actor=by.person,
        target=profile,
    )
    return profile


def rating(trainer: TrainerProfile) -> tuple[float | None, int]:
    """The trainer's average stars and how many reviews, hidden ones left out."""
    shown = trainer.reviews.filter(hidden_at__isnull=True)
    figures = shown.aggregate(average=Avg("stars"), count=Count("id"))
    average = figures["average"]
    return (round(average, 1) if average is not None else None, figures["count"])


# --- What the gym teaches ---------------------------------------------------


def list_class_types(gym: Gym, active_only: bool = True):
    types = ClassType.objects.for_gym(gym).select_related("service")
    return types.filter(is_active=True) if active_only else types


@transaction.atomic
def save_class_type(
    *,
    by: StaffAssignment,
    name: str,
    what_to_expect: str = "",
    minutes: int = 60,
    places: int = 20,
    service: Service | None = None,
    class_type: ClassType | None = None,
) -> ClassType:
    """
    Add or change something the gym teaches. Managers only.

    `service` is the price somebody without a package pays for one session. When
    it is left empty the price with the same name as the class is used, if any.
    """
    require_role(by, MANAGER_ROLES)
    name = " ".join((name or "").split())
    if not name:
        raise InvalidDetails("name", "required")
    if minutes < 5 or minutes > 300:
        raise InvalidDetails("minutes", "out_of_range")
    if places < 1 or places > 500:
        raise InvalidDetails("places", "out_of_range")
    if class_type is None:
        class_type = ClassType(gym=by.gym)
    else:
        _same_gym(by, class_type)
    clash = ClassType.objects.for_gym(by.gym).filter(name__iexact=name).exclude(pk=class_type.pk)
    if clash.exists():
        raise InvalidDetails("name", "already_used")
    class_type.name = name
    class_type.what_to_expect = what_to_expect.strip()
    class_type.minutes = minutes
    class_type.places = places
    if service is not None and (service.gym_id != by.gym.pk or not service.is_active):
        raise InvalidDetails("service", "not_offered")
    # What a place costs for somebody without a package: the price the owner
    # picked, otherwise the price with the same name (open question 23).
    class_type.service = service or (
        Service.objects.for_gym(by.gym).filter(name__iexact=name, is_active=True).first()
    )
    class_type.save()
    audit.record(
        action="class.type_saved",
        summary=f"Class “{class_type.name}” was saved",
        gym=by.gym,
        actor=by.person,
        target=class_type,
    )
    return class_type


@transaction.atomic
def archive_class_type(*, by: StaffAssignment, class_type: ClassType) -> ClassType:
    """Stop teaching something. Past classes keep their name. Managers only."""
    require_role(by, MANAGER_ROLES)
    _same_gym(by, class_type)
    class_type.is_active = False
    class_type.save(update_fields=["is_active"])
    audit.record(
        action="class.type_archived",
        summary=f"Class “{class_type.name}” is no longer taught",
        gym=by.gym,
        actor=by.person,
        target=class_type,
    )
    return class_type


# --- The timetable ----------------------------------------------------------


@transaction.atomic
def add_to_timetable(
    *,
    by: StaffAssignment,
    class_type: ClassType,
    branch: Branch,
    first_day: date,
    at: time,
    trainer: TrainerProfile | None = None,
    repeat_weeks: int = 1,
    places: int | None = None,
    minutes: int | None = None,
) -> list[ClassSession]:
    """
    Put a class on the timetable, optionally every week for a few weeks.
    Managers only. A week that already has that class at that time is skipped,
    so running this twice does not double-book the room.
    """
    require_role(by, MANAGER_ROLES)
    _same_gym(by, class_type)
    _same_gym(by, branch)
    if trainer is not None:
        _same_gym(by, trainer)
        if trainer.gives_massages:
            raise InvalidDetails("trainer", "gives_massages")
    if repeat_weeks < 1 or repeat_weeks > MAX_REPEAT_WEEKS:
        raise InvalidDetails("repeat_weeks", "out_of_range")
    if first_day < timezone.localdate():
        raise InvalidDetails("first_day", "in_the_past")

    made: list[ClassSession] = []
    for week in range(repeat_weeks):
        day = first_day + timedelta(weeks=week)
        session, created = ClassSession.objects.get_or_create(
            gym=by.gym,
            branch=branch,
            class_type=class_type,
            held_on=day,
            starts_at=at,
            defaults={
                "trainer": trainer,
                "minutes": minutes or class_type.minutes,
                "places": places or class_type.places,
                "created_by": by.person,
            },
        )
        if created:
            made.append(session)
    audit.record(
        action="class.scheduled",
        summary=f"{class_type.name} put on the timetable {len(made)} time(s) at {branch.name}",
        gym=by.gym,
        actor=by.person,
        target=class_type,
        details={"first_day": str(first_day), "at": at.strftime("%H:%M"), "made": len(made)},
    )
    return made


def helpers(session: ClassSession) -> list[TrainerProfile]:
    """Coaches helping with a class, besides its main coach."""
    return [
        h.trainer
        for h in ClassCoach.objects.for_gym(session.gym)
        .filter(session=session)
        .select_related("trainer__staff__person")
    ]


@transaction.atomic
def add_helper(*, by: StaffAssignment, session: ClassSession, trainer: TrainerProfile) -> None:
    """Another coach helps take this class. Managers only; any time, even once booked."""
    require_role(by, MANAGER_ROLES)
    _same_gym(by, session)
    _same_gym(by, trainer)
    if trainer.gives_massages:
        raise InvalidDetails("trainer", "gives_massages")
    if session.is_cancelled:
        raise InvalidDetails("session", "called_off")
    if session.trainer_id is None:
        raise InvalidDetails("trainer", "no_main_coach")
    if trainer.pk == session.trainer_id:
        raise InvalidDetails("trainer", "already_coach")
    ClassCoach.objects.get_or_create(
        gym=by.gym, session=session, trainer=trainer, defaults={"added_by": by.person}
    )
    audit.record(
        action="class.helper_added",
        summary=f"{trainer.full_name} helps take {session.class_type.name} on {session.held_on}",
        gym=by.gym,
        actor=by.person,
        target=session,
    )


@transaction.atomic
def remove_helper(*, by: StaffAssignment, session: ClassSession, trainer: TrainerProfile) -> None:
    require_role(by, MANAGER_ROLES)
    _same_gym(by, session)
    ClassCoach.objects.for_gym(by.gym).filter(session=session, trainer=trainer).delete()


def timetable(gym: Gym, start: date, days: int = 7, branch: Branch | None = None):
    """Every class from `start` for `days` days, with its trainer and bookings."""
    sessions = (
        ClassSession.objects.for_gym(gym)
        .filter(held_on__range=(start, start + timedelta(days=days - 1)))
        .select_related("class_type", "branch", "trainer__staff__person")
        .annotate(taken=Count("bookings", filter=Q(bookings__cancelled_at__isnull=True)))
    )
    if branch is not None:
        sessions = sessions.filter(branch=branch)
    return sessions


# --- Changing a class on the timetable ----------------------------------------


def booked_count(session: ClassSession) -> int:
    """How many people hold a place in this class right now."""
    return session.bookings.filter(cancelled_at__isnull=True).count()


def is_locked(session: ClassSession) -> bool:
    """
    A class somebody has booked is a promise: its day, time, branch and coach
    stay as published. A class nobody has booked can still be moved.
    """
    return booked_count(session) > 0


def _slot_in_use(session: ClassSession, *, branch, held_on, starts_at) -> bool:
    return (
        ClassSession.objects.for_gym(session.gym)
        .filter(branch=branch, class_type=session.class_type, held_on=held_on, starts_at=starts_at)
        .exclude(pk=session.pk)
        .exists()
    )


@dataclass
class SessionChange:
    changed: int  # classes that were updated
    left_alone: int  # booked (or clashing) classes that kept what was published


@transaction.atomic
def change_session(
    *,
    by: StaffAssignment,
    session: ClassSession,
    trainer: TrainerProfile | None,
    starts_at: time,
    branch: Branch,
    places: int,
    this_and_later: bool = False,
) -> SessionChange:
    """
    Change the coach, time, branch or places of a class. Managers only.

    Nothing that somebody has booked is ever changed: a booked class keeps its
    time, coach and branch, and only its places may be raised. With
    `this_and_later`, the same change is made to every later week of the same
    class (same weekday and time, same branch) that nobody has booked; booked
    weeks are left exactly as published.
    """
    require_role(by, MANAGER_ROLES)
    _same_gym(by, session)
    _same_gym(by, branch)
    if trainer is not None:
        _same_gym(by, trainer)
        if trainer.gives_massages:
            raise InvalidDetails("trainer", "gives_massages")
    if session.is_cancelled:
        raise InvalidDetails("session", "called_off")
    if starts(session) < timezone.now():
        raise InvalidDetails("session", "already_held")
    if not 1 <= places <= 500:
        raise InvalidDetails("places", "out_of_range")

    original_time, original_branch = session.starts_at, session.branch_id
    targets = [session]
    if this_and_later:
        later = ClassSession.objects.for_gym(session.gym).filter(
            class_type=session.class_type,
            branch_id=original_branch,
            starts_at=original_time,
            held_on__gt=session.held_on,
            cancelled_at__isnull=True,
        )
        targets += [
            t for t in later.order_by("held_on") if t.held_on.weekday() == session.held_on.weekday()
        ]

    changed = left_alone = 0
    for target in targets:
        booked = booked_count(target)
        moving = (
            target.trainer_id != (trainer.pk if trainer else None)
            or target.starts_at != starts_at
            or target.branch_id != branch.pk
        )
        if booked and moving:
            if target.pk == session.pk:
                raise InvalidDetails("session", "locked")
            left_alone += 1
            continue
        if booked and places < booked:
            if target.pk == session.pk:
                raise InvalidDetails("places", "below_booked")
            left_alone += 1
            continue
        if (starts_at != target.starts_at or branch.pk != target.branch_id) and _slot_in_use(
            target, branch=branch, held_on=target.held_on, starts_at=starts_at
        ):
            if target.pk == session.pk:
                raise InvalidDetails("starts_at", "already_on")
            left_alone += 1
            continue
        target.trainer = trainer
        target.starts_at = starts_at
        target.branch = branch
        target.places = places
        target.save(update_fields=["trainer", "starts_at", "branch", "places"])
        changed += 1
    audit.record(
        action="class.changed",
        summary=(
            f"{session.class_type.name} on {session.held_on} changed"
            + (f" (and {changed - 1} later week(s))" if changed > 1 else "")
        ),
        gym=by.gym,
        actor=by.person,
        target=session,
        details={"changed": changed, "left_alone": left_alone},
    )
    return SessionChange(changed=changed, left_alone=left_alone)


# --- The week as a calendar ------------------------------------------------------

HOUR_HEIGHT = 96  # pixels for one hour: tall enough for time, name and coach in full


@dataclass
class CalendarBlock:
    session: ClassSession
    top: int
    height: int
    left: float  # percent
    width: float  # percent

    @property
    def locked(self) -> bool:
        return getattr(self.session, "taken", 0) > 0


def week_calendar(sessions, start: date, days: int = 7):
    """
    The classes laid out as a calendar: a column per day and the hours running
    down. Classes at the same time sit side by side rather than on top of each
    other. Returns the hours to label and, per day, the blocks to draw.
    """
    sessions = list(sessions)
    if sessions:
        first = min(s.starts_at.hour for s in sessions)
        last = max(
            (datetime.combine(date(2000, 1, 1), s.starts_at) + timedelta(minutes=s.minutes)).hour
            + 1
            for s in sessions
        )
    else:
        first, last = 6, 21
    first, last = max(0, min(first, 6)), min(24, max(last, 21))
    columns = []
    for offset in range(days):
        day = start + timedelta(days=offset)
        todays = sorted(
            (s for s in sessions if s.held_on == day), key=lambda s: (s.starts_at, s.pk)
        )
        # Give each class a lane: the first one that is free when it starts.
        lanes: list[datetime] = []
        placed = []
        for s in todays:
            begins = datetime.combine(day, s.starts_at)
            ends = begins + timedelta(minutes=s.minutes)
            for index, busy_until in enumerate(lanes):
                if busy_until <= begins:
                    lanes[index] = ends
                    lane = index
                    break
            else:
                lanes.append(ends)
                lane = len(lanes) - 1
            placed.append((s, lane, begins))
        count = max(len(lanes), 1)
        blocks = []
        for s, lane, begins in placed:
            minutes_from_top = (begins.hour - first) * 60 + begins.minute
            blocks.append(
                CalendarBlock(
                    session=s,
                    top=round(minutes_from_top * HOUR_HEIGHT / 60),
                    height=max(40, round(s.minutes * HOUR_HEIGHT / 60) - 2),
                    left=round(lane * 100 / count, 2),
                    width=round(100 / count, 2),
                )
            )
        columns.append({"day": day, "blocks": blocks})
    return {
        "hours": list(range(first, last)),
        "height": (last - first) * HOUR_HEIGHT,
        "columns": columns,
    }


def held_counts(gym: Gym) -> dict:
    """
    Places held for people who signed up on their phone and have not yet been
    accepted at the desk, per class session (by its public id). First to ask
    keeps the place: if they never come, reception takes them off the list and
    the place is free again.
    """
    held: dict = {}
    waiting = SignUp.objects.for_gym(gym).filter(
        kind=SignUpKind.CLASS_PLACE, status=SignUpStatus.WAITING
    )
    for ref in waiting.values_list("what_ref", flat=True):
        held[ref] = held.get(ref, 0) + 1
    return held


def classes_attended_since(member: Member, since: date) -> int:
    """Classes the member actually came to on or after a day (booked is not enough)."""
    return (
        Booking.objects.for_gym(member.gym).filter(member=member, came_at__date__gte=since).count()
    )


def places_left(session: ClassSession) -> int:
    taken = session.bookings.filter(cancelled_at__isnull=True).count()
    held = held_counts(session.gym).get(session.public_id, 0)
    return max(0, session.places - taken - held)


@transaction.atomic
def cancel_session(*, by: StaffAssignment, session: ClassSession, reason: str = "") -> ClassSession:
    """
    Call off one class. The bookings stay, so the desk can tell people. Managers
    only.
    """
    require_role(by, MANAGER_ROLES)
    _same_gym(by, session)
    if session.is_cancelled:
        return session
    session.cancelled_at = timezone.now()
    session.cancel_reason = reason.strip()[:200]
    session.save(update_fields=["cancelled_at", "cancel_reason"])
    audit.record(
        action="class.cancelled",
        summary=f"{session.class_type.name} on {session.held_on} was called off",
        gym=by.gym,
        actor=by.person,
        target=session,
        details={"reason": session.cancel_reason},
    )
    return session


# --- Booking a place --------------------------------------------------------


class ClassFull(Exception):
    """Every place is taken."""


class TooLate(Exception):
    """The class has started, or is about to."""


def _is_open_for_booking(session: ClassSession) -> bool:
    if session.is_cancelled:
        return False
    return starts(session) - timedelta(minutes=CLOSES_MINUTES) > timezone.now()


@transaction.atomic
def book(*, member: Member, session: ClassSession) -> Booking:
    """
    Take a place in a class, for the member themselves. Raises ClassFull or
    TooLate. Booking again after cancelling takes the place back if there is
    still room.
    """
    if session.gym_id != member.gym_id:
        raise InvalidDetails("session", "different_gym")
    if not _is_open_for_booking(session):
        raise TooLate("Booking for this class has closed.")
    # Lock the class row so two phones cannot take the last place at once.
    locked = ClassSession.objects.select_for_update().get(pk=session.pk)
    booking = Booking.objects.filter(session=locked, member=member).first()
    if booking is not None and booking.is_open:
        return booking
    if places_left(locked) < 1:
        raise ClassFull("This class is full.")
    if booking is None:
        booking = Booking.objects.create(gym=locked.gym, session=locked, member=member)
    else:
        booking.cancelled_at = None
        booking.booked_at = timezone.now()
        booking.save(update_fields=["cancelled_at", "booked_at"])
    return booking


@transaction.atomic
def sign_up_for(
    gym: Gym,
    *,
    session: ClassSession,
    full_name: str,
    phone: str,
    pay_method: str = "",
    gender: str = "",
    date_of_birth: date | None = None,
    parent_consent: bool = False,
    invited_by: Member | None = None,
) -> SignUp:
    """
    Somebody on the gym's public page picks a class and signs up for a place.

    The place is held for them at once (first to ask keeps it). Raises ClassFull
    when no place is left: somebody still at home is told it is full, while
    reception can always let in somebody who is standing at the door. Nobody is
    charged until reception accepts.
    """
    from apps.members.services import Reserved, create_signup

    if session.gym_id != gym.pk:
        raise InvalidDetails("session", "different_gym")
    if not _is_open_for_booking(session):
        raise TooLate("Booking for this class has closed.")
    kind = session.class_type
    if kind.service is None or not kind.service.is_active or not kind.service.price_rwf:
        raise InvalidDetails("service", "not_offered")
    locked = ClassSession.objects.select_for_update().get(pk=session.pk)
    if places_left(locked) < 1:
        raise ClassFull("This class is full.")
    return create_signup(
        gym,
        full_name=full_name,
        phone=phone,
        reserved=Reserved(
            kind=SignUpKind.CLASS_PLACE,
            label=f"{kind.name}, {session.held_on:%a %d %b} at {session.starts_at:%H:%M}",
            price_rwf=kind.service.price_rwf,
            service=kind.service,
            what_ref=session.public_id,
            held_on=session.held_on,
            starts_at=session.starts_at,
        ),
        branch=session.branch,
        gender=gender,
        date_of_birth=date_of_birth,
        parent_consent=parent_consent,
        pay_method=pay_method,
        invited_by=invited_by,
    )


@transaction.atomic
def add_at_the_door(*, by: StaffAssignment, member: Member, session: ClassSession) -> Booking:
    """
    Let somebody in who is standing at the door. Front-desk roles.

    Allowed even when every place is taken and even after booking has closed:
    people do not turn up, and sometimes a crowd does. The place is marked as
    added at the door, so the owner can see how often a class overflows. This is
    for people who are at the gym; somebody still at home is told it is full.
    """
    require_role(by, (Role.OWNER, Role.BRANCH_MANAGER, Role.RECEPTIONIST))
    _same_gym(by, session)
    _same_gym(by, member)
    if session.is_cancelled:
        raise InvalidDetails("session", "cancelled")
    booking = Booking.objects.for_gym(by.gym).filter(session=session, member=member).first()
    if booking is not None and booking.is_open:
        return booking
    over = places_left(session) < 1
    if booking is None:
        booking = Booking.objects.create(
            gym=by.gym, session=session, member=member, added_at_door=over
        )
    else:
        booking.cancelled_at = None
        booking.booked_at = timezone.now()
        booking.added_at_door = over
        booking.save(update_fields=["cancelled_at", "booked_at", "added_at_door"])
    audit.record(
        action="class.added_at_door",
        summary=f"{member.full_name} was let into {session.class_type.name}"
        + (" beyond its places" if over else ""),
        gym=by.gym,
        actor=by.person,
        target=booking,
    )
    return booking


def add_at_the_door_by_phone(*, by: StaffAssignment, session: ClassSession, phone: str) -> Booking:
    """Find the member by the phone number they give at the desk, and let them in."""
    from apps.people.phones import InvalidPhoneNumber, normalize_phone

    require_role(by, (Role.OWNER, Role.BRANCH_MANAGER, Role.RECEPTIONIST))
    try:
        standard = normalize_phone(phone)
    except InvalidPhoneNumber:
        raise InvalidDetails("phone", "invalid") from None
    member = Member.objects.for_gym(by.gym).filter(person__phone=standard).first()
    if member is None:
        raise InvalidDetails("phone", "unknown")
    return add_at_the_door(by=by, member=member, session=session)


@transaction.atomic
def give_up_place(*, member: Member, session: ClassSession) -> Booking | None:
    """Give a place back, so somebody else can take it."""
    booking = Booking.objects.for_gym(session.gym).filter(session=session, member=member).first()
    if booking is None or not booking.is_open:
        return booking
    if not _is_open_for_booking(session):
        raise TooLate("It is too late to give up this place.")
    booking.cancelled_at = timezone.now()
    booking.save(update_fields=["cancelled_at"])
    return booking


def bookings_for(member: Member, since: date | None = None):
    """A member's places, soonest first, from today unless told otherwise."""
    first_day = since or timezone.localdate()
    return (
        Booking.objects.for_gym(member.gym)
        .filter(member=member, cancelled_at__isnull=True, session__held_on__gte=first_day)
        .select_related("session__class_type", "session__branch", "session__trainer__staff__person")
        .order_by("session__held_on", "session__starts_at")
    )


def who_is_coming(session: ClassSession):
    """The members with a place, for the desk and the trainer."""
    return (
        session.bookings.filter(cancelled_at__isnull=True)
        .select_related("member__person")
        .order_by("member__full_name")
    )


@transaction.atomic
def mark_came(*, by: StaffAssignment, booking: Booking, came: bool = True) -> Booking:
    """Tick someone off at the class. Any staff member who runs the floor."""
    require_role(by, (Role.OWNER, Role.BRANCH_MANAGER, Role.RECEPTIONIST, Role.TRAINER))
    _same_gym(by, booking)
    booking.came_at = timezone.now() if came else None
    booking.save(update_fields=["came_at"])
    return booking


# --- A session with a chosen trainer ----------------------------------------
#
# A trainer writes down the hours they are free. Members see those hours cut
# into slots and take one. Nothing is sold here: whether a one-to-one costs
# money, and how much, is the gym's own arrangement at reception.

SLOT_MINUTES = 60
# How far ahead a member may book a trainer.
BOOK_AHEAD_DAYS = 14


@dataclass(frozen=True)
class Slot:
    """One free hour with a trainer."""

    trainer: TrainerProfile
    branch: Branch
    held_on: date
    starts_at: time
    minutes: int

    @property
    def label(self) -> str:
        return f"{self.held_on:%a %d %b} · {self.starts_at:%H:%M}"


@transaction.atomic
def set_trainer_hours(
    *, by: StaffAssignment, trainer: TrainerProfile, windows: list[tuple[int, time, time, Branch]]
) -> int:
    """
    Replace a trainer's free hours with this list of (weekday, from, to,
    branch). Managers, or the trainer about themselves.
    """
    if by.pk != trainer.staff_id:
        require_role(by, MANAGER_ROLES)
    _same_gym(by, trainer)
    for weekday, from_time, to_time, branch in windows:
        if weekday < 0 or weekday > 6:
            raise InvalidDetails("weekday", "out_of_range")
        if from_time >= to_time:
            raise InvalidDetails("hours", "ends_before_it_starts")
        _same_gym(by, branch)
    TrainerHours.objects.for_gym(by.gym).filter(trainer=trainer).delete()
    TrainerHours.objects.bulk_create(
        [
            TrainerHours(
                gym=by.gym, trainer=trainer, branch=branch, weekday=day, starts_at=a, ends_at=b
            )
            for day, a, b, branch in windows
        ]
    )
    audit.record(
        action="class.trainer_hours_set",
        summary=f"{trainer.full_name}'s free hours were set ({len(windows)} window(s))",
        gym=by.gym,
        actor=by.person,
        target=trainer,
    )
    return len(windows)


def free_slots(trainer: TrainerProfile, today: date, days: int = BOOK_AHEAD_DAYS) -> list[Slot]:
    """
    The hours this trainer still has free, from tomorrow onwards. Hours already
    taken by a personal session are left out; classes they teach are too.
    """
    windows = list(TrainerHours.objects.for_gym(trainer.gym).filter(trainer=trainer))
    if not windows:
        return []
    last_day = today + timedelta(days=days)
    taken = {
        (s.held_on, s.starts_at)
        for s in PersonalSession.objects.for_gym(trainer.gym).filter(
            trainer=trainer, cancelled_at__isnull=True, held_on__range=(today, last_day)
        )
    }
    teaching = {
        (s.held_on, s.starts_at)
        for s in ClassSession.objects.for_gym(trainer.gym).filter(
            trainer=trainer, cancelled_at__isnull=True, held_on__range=(today, last_day)
        )
    }
    slots: list[Slot] = []
    for offset in range(1, days + 1):
        day = today + timedelta(days=offset)
        for window in windows:
            if window.weekday != day.weekday():
                continue
            moment = datetime.combine(day, window.starts_at)
            closing = datetime.combine(day, window.ends_at)
            while moment + timedelta(minutes=SLOT_MINUTES) <= closing:
                at = moment.time()
                if (day, at) not in taken and (day, at) not in teaching:
                    slots.append(
                        Slot(
                            trainer=trainer,
                            branch=window.branch,
                            held_on=day,
                            starts_at=at,
                            minutes=SLOT_MINUTES,
                        )
                    )
                moment += timedelta(minutes=SLOT_MINUTES)
    return sorted(slots, key=lambda s: (s.held_on, s.starts_at))


@transaction.atomic
def book_trainer(
    *,
    member: Member,
    trainer: TrainerProfile,
    held_on: date,
    at: time,
    note: str = "",
    online: bool = False,
) -> PersonalSession:
    """
    Book one hour with a trainer. Raises TooLate if that hour is not free, so
    two members cannot take the same hour.
    """
    if trainer.gym_id != member.gym_id:
        raise InvalidDetails("trainer", "different_gym")
    if not trainer.takes_personal_sessions or not trainer.is_listed:
        raise InvalidDetails("trainer", "not_available")
    if online and not trainer.online_link:
        raise InvalidDetails("online", "no_link")
    today = timezone.localdate()
    free = {(s.held_on, s.starts_at): s for s in free_slots(trainer, today)}
    slot = free.get((held_on, at))
    if slot is None:
        raise TooLate("That hour is no longer free.")
    session = PersonalSession.objects.create(
        gym=trainer.gym,
        trainer=trainer,
        member=member,
        branch=slot.branch,
        held_on=held_on,
        starts_at=at,
        minutes=slot.minutes,
        note=note.strip()[:200],
        online=online,
    )
    return session


# Where a coach's call link may point: video-call services people already use.
CALL_HOSTS = (
    "meet.google.com",
    "zoom.us",
    "wa.me",
    "teams.microsoft.com",
    "teams.live.com",
    "meet.jit.si",
    "whereby.com",
)


def set_online_link(*, by: StaffAssignment, trainer: TrainerProfile, link: str) -> TrainerProfile:
    """
    The coach's own video-call link for online one-to-ones (decision 0067). Only
    known call services are accepted, so members are never sent somewhere odd.
    Empty switches online sessions off for new bookings.
    """
    if by.pk != trainer.staff_id:
        require_role(by, FRONT_DESK_ROLES)
    _same_gym(by, trainer)
    link = (link or "").strip()
    if link:
        parsed = urlparse(link)
        host = (parsed.hostname or "").lower()
        allowed = any(host == h or host.endswith("." + h) for h in CALL_HOSTS)
        if parsed.scheme != "https" or not allowed:
            raise InvalidDetails("online_link", "not_a_call_link")
    trainer.online_link = link[:300]
    trainer.save(update_fields=["online_link", "updated_at"])
    return trainer


@transaction.atomic
def cancel_personal_session(
    *, session: PersonalSession, by: StaffAssignment | None = None, member: Member | None = None
) -> PersonalSession:
    """Call off a one-to-one. Either the member who booked it, or gym staff."""
    if member is not None and session.member_id != member.pk:
        raise InvalidDetails("session", "not_yours")
    if by is not None:
        _same_gym(by, session)
    if session.is_cancelled:
        return session
    session.cancelled_at = timezone.now()
    session.cancelled_by = by.person if by is not None else member.person if member else None
    session.save(update_fields=["cancelled_at", "cancelled_by"])
    return session


def personal_sessions_for(member: Member, since: date | None = None):
    """A member's one-to-ones still to come."""
    first_day = since or timezone.localdate()
    return (
        PersonalSession.objects.for_gym(member.gym)
        .filter(member=member, cancelled_at__isnull=True, held_on__gte=first_day)
        .select_related("trainer__staff__person", "branch")
        .order_by("held_on", "starts_at")
    )


def trainer_diary(trainer: TrainerProfile, start: date, days: int = 7):
    """What a trainer has on: their classes and their one-to-ones together."""
    last_day = start + timedelta(days=days - 1)
    classes = (
        ClassSession.objects.for_gym(trainer.gym)
        .filter(trainer=trainer, held_on__range=(start, last_day))
        .select_related("class_type", "branch")
        .annotate(taken=Count("bookings", filter=Q(bookings__cancelled_at__isnull=True)))
    )
    personal = (
        PersonalSession.objects.for_gym(trainer.gym)
        .filter(trainer=trainer, cancelled_at__isnull=True, held_on__range=(start, last_day))
        .select_related("member__person", "branch")
    )
    return sorted([*classes, *personal], key=lambda item: (item.held_on, item.starts_at))


# --- Reviews ----------------------------------------------------------------


def may_review(member: Member, session: ClassSession) -> bool:
    """A member may review a class they actually attended, once."""
    if session.trainer_id is None or session.is_cancelled:
        return False
    if starts(session) > timezone.now():
        return False
    came = Booking.objects.for_gym(session.gym).filter(
        session=session, member=member, cancelled_at__isnull=True
    )
    if not came.exists():
        return False
    return not Review.objects.for_gym(session.gym).filter(member=member, session=session).exists()


@transaction.atomic
def leave_review(*, member: Member, session: ClassSession, stars: int, words: str = "") -> Review:
    """
    A member's stars and words about the trainer who took a class they came to.
    Everyone sees it, so only someone who was there may write one.
    """
    if not may_review(member, session):
        raise InvalidDetails("session", "cannot_review")
    if stars < 1 or stars > 5:
        raise InvalidDetails("stars", "out_of_range")
    return Review.objects.create(
        gym=session.gym,
        trainer=session.trainer,
        member=member,
        session=session,
        stars=stars,
        words=words.strip()[:2000],
    )


def reviews_of(trainer: TrainerProfile, limit: int = 20):
    """What members said about a trainer, newest first, hidden ones left out."""
    return (
        trainer.reviews.filter(hidden_at__isnull=True)
        .select_related("member", "session__class_type")
        .order_by("-created_at")[:limit]
    )


@transaction.atomic
def hide_review(*, by: StaffAssignment, review: Review, reason: str) -> Review:
    """
    Take a review out of public view, keeping the row. Managers only, and the
    reason is written down, so this cannot be used quietly to bury criticism.
    """
    require_role(by, MANAGER_ROLES)
    _same_gym(by, review)
    reason = " ".join((reason or "").split())
    if not reason:
        raise InvalidDetails("reason", "required")
    review.hidden_at = timezone.now()
    review.hidden_reason = reason[:200]
    review.save(update_fields=["hidden_at", "hidden_reason"])
    audit.record(
        action="class.review_hidden",
        summary=f"A review of {review.trainer.full_name} was hidden",
        gym=by.gym,
        actor=by.person,
        target=review,
        details={"reason": review.hidden_reason, "stars": review.stars},
    )
    return review


# --- What runs every week -----------------------------------------------------

# How many weeks ahead to read when working out the pattern.
PATTERN_WEEKS = 4


@dataclass(frozen=True)
class WeeklySlot:
    """
    One line of "what we do every week": Spinning, Wednesdays, 07:30 to 08:30.

    Nothing stores a repeating timetable; this is read back from the classes
    that are actually scheduled, so it can never disagree with them.
    """

    class_name: str
    weekdays: tuple[int, ...]
    starts_at: time
    minutes: int
    branch_name: str
    trainer_names: tuple[str, ...]

    @property
    def ends_at(self) -> time:
        finish = datetime.combine(date(2000, 1, 1), self.starts_at) + timedelta(
            minutes=self.minutes
        )
        return finish.time()

    @property
    def weekday_names(self) -> list[str]:
        return [WEEKDAY_NAMES[day] for day in self.weekdays]

    @property
    def every_day_of(self) -> str:
        names = self.weekday_names
        if len(names) == 1:
            return names[0]
        return f"{', '.join(names[:-1])} and {names[-1]}"


def weekly_pattern(
    gym: Gym, branch: Branch | None = None, *, from_day: date | None = None
) -> list[WeeklySlot]:
    """
    What this gym does every week, in words: which class, which days, what time.

    A class counts as weekly when the same class, at the same time, on the same
    weekday, is scheduled in at least two of the coming weeks. A one-off is
    left out, because it is already in the timetable below.
    """
    start = from_day or timezone.localdate()
    sessions = (
        ClassSession.objects.for_gym(gym)
        .filter(
            held_on__range=(start, start + timedelta(days=PATTERN_WEEKS * 7 - 1)),
            cancelled_at__isnull=True,
        )
        .select_related("class_type", "branch", "trainer__staff__person")
    )
    if branch is not None:
        sessions = sessions.filter(branch=branch)

    # (class, time, minutes, branch, weekday) -> the weeks it was seen in
    seen: dict[tuple, set[int]] = {}
    trainers: dict[tuple, set[str]] = {}
    for session in sessions:
        key = (
            session.class_type.name,
            session.starts_at,
            session.minutes,
            session.branch.name,
            session.held_on.weekday(),
        )
        seen.setdefault(key, set()).add((session.held_on - start).days // 7)
        if session.trainer_id is not None:
            trainers.setdefault(key, set()).add(session.trainer.full_name)

    # Gather the weekdays back together under one class and time.
    slots: dict[tuple, set[int]] = {}
    who: dict[tuple, set[str]] = {}
    for key, weeks in seen.items():
        if len(weeks) < 2:
            continue  # a one-off, not a weekly fixture
        name, starts_at, minutes, branch_name, weekday = key
        slot = (name, starts_at, minutes, branch_name)
        slots.setdefault(slot, set()).add(weekday)
        who.setdefault(slot, set()).update(trainers.get(key, ()))

    return [
        WeeklySlot(
            class_name=name,
            weekdays=tuple(sorted(weekdays)),
            starts_at=starts_at,
            minutes=minutes,
            branch_name=branch_name,
            trainer_names=tuple(sorted(who[(name, starts_at, minutes, branch_name)])),
        )
        for (name, starts_at, minutes, branch_name), weekdays in sorted(
            slots.items(), key=lambda row: (row[0][1], row[0][0])
        )
    ]


# --- What a coach sees of their own work -------------------------------------

# Someone who has done this many of a coach's sessions in the last month is
# one of their regulars.
REGULAR_SESSIONS = 3
# A coach's person who has not been through the gym door for this long has
# started to drift, and is worth a message while they still might come back.
SLIPPING_DAYS = 14
# How far back "my people" reaches. Someone last seen six months ago is a
# memory, not a client.
HISTORY_DAYS = 180


@dataclass
class Person:
    """One of a coach's people, and everything the coach needs to act."""

    member: Member
    sessions: int
    recent_sessions: int
    first_on: date
    last_on: date
    last_seen_on: date | None = None
    days_quiet: int | None = None
    membership: object = None

    @property
    def is_new(self) -> bool:
        return (timezone.localdate() - self.first_on).days <= SLIPPING_DAYS

    @property
    def is_regular(self) -> bool:
        return self.recent_sessions >= REGULAR_SESSIONS

    @property
    def is_slipping(self) -> bool:
        return self.days_quiet is not None and self.days_quiet >= SLIPPING_DAYS


def my_people(trainer: TrainerProfile, today: date | None = None) -> list[Person]:
    """
    Everyone who has trained with this coach: their classes and their
    one-to-one sessions, together.

    A coach's people are only the ones who came to them. The rest of the
    gym's members are not theirs to see.
    """
    today = timezone.localdate() if today is None else today
    since = today - timedelta(days=HISTORY_DAYS)
    recent_since = today - timedelta(days=30)
    # Someone booked in with this coach is already one of their people, so the
    # coach can confirm the session before it happens.
    until = today + timedelta(days=BOOK_AHEAD_DAYS)

    found: dict[int, dict] = {}

    def note(member_id: int, day: date, came: bool):
        row = found.setdefault(
            member_id, {"sessions": 0, "recent": 0, "first": day, "last": day, "came": None}
        )
        row["sessions"] += 1
        row["recent"] += 1 if recent_since <= day <= today else 0
        row["first"] = min(row["first"], day)
        row["last"] = max(row["last"], day)
        if came:
            # The last day we know they were actually in the building with
            # this coach. A booking nobody turned up to does not count.
            row["came"] = day if row["came"] is None else max(row["came"], day)

    booked = list(
        Booking.objects.for_gym(trainer.gym)
        .filter(
            session__trainer=trainer,
            session__held_on__range=(since, until),
            session__cancelled_at__isnull=True,
            cancelled_at__isnull=True,
        )
        .values_list("member_id", "session__held_on", "came_at")
    )
    one_to_one = list(
        PersonalSession.objects.for_gym(trainer.gym)
        .filter(trainer=trainer, held_on__range=(since, until), cancelled_at__isnull=True)
        .values_list("member_id", "held_on")
    )
    everyone = {row[0] for row in booked} | {row[0] for row in one_to_one}
    door = attendance.who_came_on(trainer.gym, everyone, since, today)

    for member_id, day, came_at in booked:
        # Ticked off at the class, or let in at the door that day: either way
        # they were there. Not every gym ticks the class list.
        note(member_id, day, came=came_at is not None or (member_id, day) in door)

    for member_id, day in one_to_one:
        # A one-to-one is not ticked off at the desk; the day it was held is
        # the record that it happened.
        note(member_id, day, came=day <= today)

    if not found:
        return []

    people = {
        member.id: member
        for member in Member.objects.for_gym(trainer.gym)
        .filter(id__in=found)
        .select_related("person")
    }
    last_seen = attendance.last_seen_for(trainer.gym, set(found))
    running = {
        membership.member_id: membership
        for membership in members.running_on(trainer.gym, today).select_related("package")
    }

    rows = []
    for member_id, row in found.items():
        member = people.get(member_id)
        if member is None:
            continue
        # "Last came" is the later of the door and the gym floor: a member
        # ticked off at this coach's class was there, whether or not anyone
        # checked them in at the desk.
        seen = max(filter(None, (last_seen.get(member_id), row["came"])), default=None)
        rows.append(
            Person(
                member=member,
                sessions=row["sessions"],
                recent_sessions=row["recent"],
                first_on=row["first"],
                last_on=row["last"],
                last_seen_on=seen,
                days_quiet=(today - seen).days if seen else None,
                membership=running.get(member_id),
            )
        )
    rows.sort(key=lambda person: person.last_on, reverse=True)
    return rows


def my_numbers(trainer: TrainerProfile, start: date, end: date) -> dict:
    """
    A coach's own figures: how much work they did, and how much of it stuck.

    Deliberately not money. A coach who is told to sell stops being a coach,
    and "people who kept coming" is the same business result said in a way
    they can be proud of.
    """
    end = min(end, timezone.localdate())
    classes_held = (
        ClassSession.objects.for_gym(trainer.gym)
        .filter(trainer=trainer, held_on__range=(start, end), cancelled_at__isnull=True)
        .count()
    )
    personal_held = (
        PersonalSession.objects.for_gym(trainer.gym)
        .filter(trainer=trainer, held_on__range=(start, end), cancelled_at__isnull=True)
        .count()
    )
    # Who they actually trained in this window: a place booked for next week
    # is not work done this month.
    booked = list(
        Booking.objects.for_gym(trainer.gym)
        .filter(
            session__trainer=trainer,
            session__held_on__range=(start, end),
            session__cancelled_at__isnull=True,
            cancelled_at__isnull=True,
        )
        .values_list("member_id", "session__held_on", "came_at")
    )
    door = attendance.who_came_on(trainer.gym, {row[0] for row in booked}, start, end)
    came = {
        member_id
        for member_id, day, came_at in booked
        if came_at is not None or (member_id, day) in door
    }
    came |= set(
        PersonalSession.objects.for_gym(trainer.gym)
        .filter(trainer=trainer, held_on__range=(start, end), cancelled_at__isnull=True)
        .values_list("member_id", flat=True)
    )
    people = my_people(trainer, end)
    in_window = [p for p in people if p.member.pk in came]
    rating = reviews_of(trainer, limit=500).aggregate(stars=Avg("stars"))["stars"]
    came_for_me = members.joined_for_coach(trainer.gym, trainer.full_name, start, end)
    return {
        "classes_held": classes_held,
        "personal_held": personal_held,
        "sessions_held": classes_held + personal_held,
        "people": len(in_window),
        "regulars": sum(1 for p in in_window if p.is_regular),
        "slipping": sum(1 for p in people if p.is_slipping),
        "new_people": sum(1 for p in in_window if p.first_on >= start),
        "stars": round(rating, 1) if rating else None,
        "came_for_me": came_for_me,
    }


def my_day(trainer: TrainerProfile, day: date | None = None) -> dict:
    """This coach's work today: classes, one-to-ones, and who is booked."""
    day = timezone.localdate() if day is None else day
    sessions = list(
        ClassSession.objects.for_gym(trainer.gym)
        .filter(trainer=trainer, held_on=day, cancelled_at__isnull=True)
        .select_related("class_type", "branch")
        .prefetch_related("bookings__member__person")
        .order_by("starts_at")
    )
    personal = list(
        PersonalSession.objects.for_gym(trainer.gym)
        .filter(trainer=trainer, held_on=day, cancelled_at__isnull=True)
        .select_related("member__person", "branch")
        .order_by("starts_at")
    )
    known = {person.member.pk for person in my_people(trainer, day) if person.first_on < day}
    for session in sessions:
        session.coming = [b for b in session.bookings.all() if b.cancelled_at is None]
        session.first_timers = [b for b in session.coming if b.member_id not in known]
    for one in personal:
        one.first_time = one.member_id not in known
    return {"day": day, "sessions": sessions, "personal": personal}
