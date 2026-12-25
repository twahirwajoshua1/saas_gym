"""
Business rules for checking members in.

The central question is `assess(member)`: may this member come in today, and if
not, why not? The screen shows the answer; `check_in` enforces it.
"""

import hashlib
import hmac
import math
import time
from dataclasses import dataclass
from datetime import date, timedelta

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count, Exists, Max, OuterRef, Subquery
from django.utils import timezone

from apps.attendance.models import CheckIn, CheckInActivity, CheckInMethod, GuestRule, GuestVisit
from apps.audit import services as audit
from apps.billing import services as billing_services
from apps.core import streaks
from apps.gyms.models import Branch, Gym, StaffAssignment
from apps.gyms.permissions import CHECK_IN_ROLES, MANAGER_ROLES, require_role
from apps.members import portal as member_portal
from apps.members import services as member_services
from apps.members.models import Member, Membership, SelfCheckIn
from apps.modules import services as module_services
from apps.modules.catalog import ATTENDANCE_ACCESS
from apps.people.phones import InvalidPhoneNumber, normalize_phone

# A membership with this many days left (or fewer) gets a "renew soon" warning.
EXPIRING_SOON_DAYS = 7

MAX_SEARCH_RESULTS = 8
MIN_SEARCH_LENGTH = 2


class Reason:
    """Why a member may not come in."""

    NO_MEMBERSHIP = "no_membership"
    EXPIRED = "expired"
    NOT_STARTED = "not_started"
    FROZEN = "frozen"


@dataclass(frozen=True)
class Assessment:
    """The answer to "may this member come in today?", with what the desk should know."""

    member: Member
    allowed: bool
    reason: str = ""  # one of Reason, when not allowed
    frozen_until: date | None = None
    membership: Membership | None = None  # the valid one, or the one that explains the refusal
    days_left: int = 0
    expiring_soon: bool = False
    owes_rwf: int = 0
    already_today: CheckIn | None = None
    # What their package lets them do today, so the desk can tick it off.
    choices: tuple = ()


class NotAllowedIn(Exception):
    """The member has no membership that is valid today."""

    def __init__(self, assessment: Assessment):
        self.assessment = assessment
        super().__init__(f"{assessment.member.full_name} may not come in: {assessment.reason}")


class BranchNeeded(Exception):
    """The gym has several branches and the desk has not said which one it is."""


def attendance_enabled(gym: Gym) -> bool:
    return module_services.is_enabled(gym, ATTENDANCE_ACCESS)


def _require_attendance(gym: Gym) -> None:
    if not attendance_enabled(gym):
        raise PermissionDenied("Attendance and Access is not switched on for this gym.")


def assess(member: Member, on: date | None = None) -> Assessment:
    """Work out whether a member may come in today, and what the desk should be told."""
    today = on or timezone.localdate()
    owes = 0
    if billing_services.payments_enabled(member.gym):
        owes = max(billing_services.member_balance(member), 0)

    current = member_services.current_membership(member, on=today)
    freeze = member_services.freeze_on(current, today) if current is not None else None
    if freeze is not None:
        return Assessment(
            member=member,
            allowed=False,
            reason=Reason.FROZEN,
            membership=current,
            frozen_until=freeze.end_date,
            owes_rwf=owes,
        )
    if current is not None:
        days_left = (current.end_date - today).days + 1
        already = (
            CheckIn.objects.for_gym(member.gym).filter(member=member, checked_in_on=today).first()
        )
        return Assessment(
            member=member,
            allowed=True,
            membership=current,
            days_left=days_left,
            expiring_soon=current.is_renewable and days_left <= EXPIRING_SOON_DAYS,
            owes_rwf=owes,
            already_today=already,
            choices=tuple(member_services.allowed_services(member, today)),
        )

    # Somebody may have bought a book of visits instead of a membership, for
    # example 15 swimming tickets. Those let them in too, while visits remain.
    books = member_services.usable_ticketbooks(member, today)
    if books:
        already = (
            CheckIn.objects.for_gym(member.gym).filter(member=member, checked_in_on=today).first()
        )
        return Assessment(
            member=member,
            allowed=True,
            owes_rwf=owes,
            already_today=already,
            choices=tuple(member_services.allowed_services(member, today)),
        )

    live = member_services.memberships_for(member).filter(cancelled_at__isnull=True)
    upcoming = live.filter(start_date__gt=today).order_by("start_date").first()
    if upcoming is not None:
        return Assessment(
            member=member,
            allowed=False,
            reason=Reason.NOT_STARTED,
            membership=upcoming,
            owes_rwf=owes,
        )
    last = live.filter(end_date__lt=today).order_by("-end_date").first()
    if last is not None:
        return Assessment(
            member=member, allowed=False, reason=Reason.EXPIRED, membership=last, owes_rwf=owes
        )
    return Assessment(member=member, allowed=False, reason=Reason.NO_MEMBERSHIP, owes_rwf=owes)


def find_for_check_in(gym: Gym, query: str) -> list[Assessment]:
    """Members matching part of a name or phone number, each with their assessment."""
    query = " ".join((query or "").split())
    if len(query) < MIN_SEARCH_LENGTH:
        return []
    # A QR scanner (or the camera) types the member's card link into the box.
    if member_services.CARD_LINK_PATTERN.fullmatch(query) or "/card/" in query:
        member = member_services.find_by_card_code(gym, query)
        return [assess(member)] if member else []
    members = member_services.search_members(gym, query)[:MAX_SEARCH_RESULTS]
    return [assess(member) for member in members]


def desk_branch(by: StaffAssignment, chosen: Branch | None = None) -> Branch:
    """
    The branch a check-in happens at: the staff member's own branch if they are
    limited to one, otherwise the one they chose, otherwise the gym's only branch.

    Raises BranchNeeded when the gym has several and none was chosen.
    """
    if by.branch_id is not None:
        return by.branch
    if chosen is not None:
        if chosen.gym_id != by.gym_id or not chosen.is_active:
            raise PermissionDenied("That branch belongs to a different gym.")
        return chosen
    branches = list(Branch.objects.for_gym(by.gym).filter(is_active=True)[:2])
    if len(branches) == 1:
        return branches[0]
    raise BranchNeeded("Choose which branch this desk is at.")


@transaction.atomic
def check_in(
    *,
    by: StaffAssignment,
    member: Member,
    branch: Branch | None = None,
    method: str = CheckInMethod.MANUAL,
) -> tuple[CheckIn, bool]:
    """
    Record that a member came in today.

    Returns the check-in and whether it is new. A second check-in on the same
    day returns the first one and records nothing. Raises NotAllowedIn when the
    member has no membership valid today, and BranchNeeded (see desk_branch).

    Check-ins are not written to the audit log: there are hundreds a day, and
    each one already records who admitted the member and when.
    """
    require_role(by, CHECK_IN_ROLES)
    _require_attendance(by.gym)
    if member.gym_id != by.gym_id:
        raise PermissionDenied("That member belongs to a different gym.")

    assessment = assess(member)
    if not assessment.allowed:
        raise NotAllowedIn(assessment)

    # get_or_create relies on the "one per member per day" rule in the database,
    # so two taps at the same moment still give one check-in.
    visit, is_new = CheckIn.objects.get_or_create(
        gym=by.gym,
        member=member,
        checked_in_on=timezone.localdate(),
        defaults={
            "branch": desk_branch(by, branch),
            "membership": assessment.membership,
            "method": method,
            "admitted_by": by.person,
        },
    )
    if is_new:
        _after_new_visit(member)
    return visit, is_new


OFFLINE_HOURS = 72


def _offline_branch(by: StaffAssignment) -> Branch:
    try:
        return desk_branch(by, None)
    except BranchNeeded:
        return Branch.objects.for_gym(by.gym).filter(is_active=True).order_by("id").first()


def check_in_from_queue(*, by: StaffAssignment, member: Member, at) -> str:
    """
    A check-in the desk wrote down while the internet was down (decision 0072),
    sent when it came back. Returns "new", "already" or "refused" (no membership
    valid that day: the desk is shown who, to sort out with the member).
    """
    require_role(by, CHECK_IN_ROLES)
    _require_attendance(by.gym)
    if member.gym_id != by.gym_id:
        raise PermissionDenied("That member belongs to a different gym.")
    now = timezone.now()
    if not now - timedelta(hours=OFFLINE_HOURS) <= at <= now + timedelta(minutes=5):
        return "refused"
    day = timezone.localdate(at)
    membership = (
        Membership.objects.for_gym(by.gym)
        .filter(member=member, cancelled_at__isnull=True, start_date__lte=day, end_date__gte=day)
        .order_by("-end_date")
        .first()
    )
    if membership is None:
        return "refused"
    visit, is_new = CheckIn.objects.get_or_create(
        gym=by.gym,
        member=member,
        checked_in_on=day,
        defaults={
            "branch": _offline_branch(by),
            "membership": membership,
            "method": CheckInMethod.OFFLINE,
            "admitted_by": by.person,
            "checked_in_at": at,
        },
    )
    if is_new:
        _after_new_visit(member)
    return "new" if is_new else "already"


def self_check_in(*, gym: Gym, branch: Branch, member: Member) -> tuple[CheckIn, bool]:
    """
    A member scanned their own card at the entrance tablet of `branch`.

    The caller has already checked that the request comes from a tablet
    connected to this gym. The same rules apply as at the desk.
    """
    _require_attendance(gym)
    if member.gym_id != gym.id or branch.gym_id != gym.id:
        raise PermissionDenied("That member belongs to a different gym.")
    assessment = assess(member)
    if not assessment.allowed:
        raise NotAllowedIn(assessment)
    visit, is_new = CheckIn.objects.get_or_create(
        gym=gym,
        member=member,
        checked_in_on=timezone.localdate(),
        defaults={
            "branch": branch,
            "membership": assessment.membership,
            "method": CheckInMethod.TABLET,
            "admitted_by": None,
        },
    )
    if is_new:
        _after_new_visit(member)
    return visit, is_new


# --- Members who scan the gym themselves ------------------------------------
#
# The gym shows a QR code (printed on the wall, or changing every 30 seconds on
# the door tablet). The member scans it with their own phone. The code proves
# the member is looking at the gym's code, not at a photo sent to them; the
# optional location check proves they are near the gym.

DOOR_CODE_SECONDS = 30
EARTH_RADIUS_METRES = 6_371_000


class SelfCheckInOff(Exception):
    """This gym has not turned on checking in by yourself."""


class WrongCode(Exception):
    """The code is not the gym's current one (an old print, or a photo of a door code)."""


class LocationNeeded(Exception):
    """The gym wants to know the member is nearby and the phone did not say where it is."""


class TooFar(Exception):
    """The phone is further from the gym than the gym allows."""

    def __init__(self, metres: int):
        super().__init__(metres)
        self.metres = metres


def _mac(*parts) -> str:
    key = settings.SECRET_KEY.encode()
    return hmac.new(key, ":".join(str(p) for p in parts).encode(), hashlib.sha256).hexdigest()[:20]


def printed_code(branch: Branch) -> str:
    """The code on this branch's printed card. It changes only when the owner asks."""
    card = member_portal.settings_for(branch.gym).card_code
    return _mac("print", branch.gym_id, branch.id, card)


def door_code(branch: Branch, at: float | None = None) -> str:
    """The code the door tablet shows right now. It changes every 30 seconds."""
    card = member_portal.settings_for(branch.gym).card_code
    window = int((time.time() if at is None else at) // DOOR_CODE_SECONDS)
    return _mac("door", branch.gym_id, branch.id, card, window)


def _way_scanned(branch: Branch, rules, code: str) -> str | None:
    """
    Which of the gym's codes was scanned: the printed card, the door tablet,
    or neither (a wrong code, or one the gym has switched off).
    """
    code = (code or "").strip()
    if rules.card_scan_on and hmac.compare_digest(code, printed_code(branch)):
        return SelfCheckIn.CARD
    if rules.tablet_scan_on:
        # The one a moment ago still works, so a scan that straddles a change is not lost.
        now = time.time()
        if any(
            hmac.compare_digest(code, door_code(branch, at))
            for at in (now, now - DOOR_CODE_SECONDS)
        ):
            return SelfCheckIn.TABLET
    return None


def metres_between(lat1, lon1, lat2, lon2) -> float:
    p1, p2 = math.radians(float(lat1)), math.radians(float(lat2))
    dp, dl = p2 - p1, math.radians(float(lon2) - float(lon1))
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_METRES * math.asin(math.sqrt(a))


@transaction.atomic
def check_in_by_scan(
    *, member: Member, branch: Branch, code: str, latitude=None, longitude=None
) -> tuple[CheckIn, bool]:
    """
    The member scanned the gym's code with their own phone.

    Raises SelfCheckInOff, WrongCode, LocationNeeded, TooFar or NotAllowedIn.
    Returns the visit and whether it is new (a second scan the same day finds
    the first visit, as at the desk).
    """
    gym = member.gym
    _require_attendance(gym)
    if branch.gym_id != gym.id:
        raise PermissionDenied("That branch belongs to a different gym.")
    rules = member_portal.settings_for(gym)
    if not (rules.card_scan_on or rules.tablet_scan_on):
        raise SelfCheckInOff()
    way = _way_scanned(branch, rules, code)
    if way is None:
        raise WrongCode()

    if rules.location_check and rules.gym_latitude is not None:
        if latitude is None or longitude is None:
            raise LocationNeeded()
        away = metres_between(latitude, longitude, rules.gym_latitude, rules.gym_longitude)
        if away > rules.radius_metres:
            raise TooFar(int(away))

    assessment = assess(member)
    if not assessment.allowed:
        raise NotAllowedIn(assessment)
    method = CheckInMethod.PRINTED if way == SelfCheckIn.CARD else CheckInMethod.DOOR
    visit, is_new = CheckIn.objects.get_or_create(
        gym=gym,
        member=member,
        checked_in_on=timezone.localdate(),
        defaults={
            "branch": branch,
            "membership": assessment.membership,
            "method": method,
            "admitted_by": None,
        },
    )
    if is_new:
        _after_new_visit(member)
    return visit, is_new


def streak_of(member: Member, today: date | None = None):
    """The member's streak, with the number of visits a week that this gym counts."""
    today = today or timezone.localdate()
    goal = member_portal.settings_for(member.gym).streak_visits_per_week
    return streaks.compute(visit_days(member, today - timedelta(weeks=60)), today, goal)


def _after_new_visit(member: Member) -> None:
    """A visit was just written: the streak may have reached the gym's reward."""
    member_portal.earn_streak_reward(member=member, streak=streak_of(member))


def visit_days(member: Member, since: date) -> list[date]:
    """The days a member came in since a day: what their streak is made of."""
    return list(
        CheckIn.objects.filter(member=member, checked_in_on__gte=since).values_list(
            "checked_in_on", flat=True
        )
    )


def busiest_hours(gym: Gym, since: date) -> list[tuple[int, int]]:
    """Check-ins per hour of the day (Kigali time) since a day: [(hour, count), ...]."""
    counts: dict[int, int] = {}
    for at in (
        CheckIn.objects.for_gym(gym)
        .filter(checked_in_on__gte=since)
        .values_list("checked_in_at", flat=True)
    ):
        hour = timezone.localtime(at).hour
        counts[hour] = counts.get(hour, 0) + 1
    return sorted(counts.items())


def streak_at_risk(gym: Gym, today: date, goal: int = 2) -> list[Member]:
    """
    Members who reached the weekly goal last week but not yet this week: a
    friendly reminder now keeps their habit going. Only from Thursday on.
    """
    if today.weekday() < 3:
        return []
    this_week = today - timedelta(days=today.weekday())
    last_week = this_week - timedelta(days=7)
    visits = CheckIn.objects.for_gym(gym).filter(checked_in_on__gte=last_week)
    last, now = {}, {}
    for member_id, day in visits.values_list("member_id", "checked_in_on"):
        bucket = now if day >= this_week else last
        bucket[member_id] = bucket.get(member_id, 0) + 1
    ids = [m for m, n in last.items() if n >= goal and now.get(m, 0) < goal]
    return list(Member.objects.for_gym(gym).filter(id__in=ids).order_by("full_name"))


def check_ins_on(gym: Gym, day: date):
    """Everyone who came in on a day, most recent first."""
    return (
        CheckIn.objects.for_gym(gym)
        .filter(checked_in_on=day)
        .select_related("member", "branch", "admitted_by")
    )


def visits_for(member: Member):
    """A member's visits, most recent first."""
    return CheckIn.objects.for_gym(member.gym).filter(member=member).select_related("branch")


def quiet_members(gym: Gym, today: date, after_days: int = 3, before_days: int = 7):
    """
    Members who still have a valid membership but whose last visit was between
    `after_days` and `before_days` ago: people slipping away, while a short
    message can still bring them back. Longest absent first.
    """
    last_allowed = today - timedelta(days=after_days)
    first_allowed = today - timedelta(days=before_days)
    recent = (
        CheckIn.objects.for_gym(gym)
        .values("member_id")
        .annotate(last_visit=Max("checked_in_on"))
        .filter(last_visit__range=(first_allowed, last_allowed))
    )
    members = member_services.members_with_valid_membership(gym, today).filter(
        id__in=Subquery(recent.values("member_id"))
    )
    return members.select_related("person").order_by("full_name")


# --- Figures for the owner --------------------------------------------------


def last_seen_for(gym: Gym, member_ids) -> dict[int, date]:
    """The day each of these members last came in."""
    rows = (
        CheckIn.objects.for_gym(gym)
        .filter(member_id__in=member_ids)
        .values("member_id")
        .annotate(last=Max("checked_in_on"))
    )
    return {row["member_id"]: row["last"] for row in rows}


def visit_counts(gym: Gym, member_ids, start: date, end: date) -> dict[int, int]:
    """How many times each of these members came, between two days."""
    rows = (
        CheckIn.objects.for_gym(gym)
        .filter(member_id__in=member_ids, checked_in_on__range=(start, end))
        .values("member_id")
        .annotate(times=Count("id"))
    )
    return {row["member_id"]: row["times"] for row in rows}


def who_came_on(gym: Gym, member_ids, start: date, end: date) -> set[tuple[int, date]]:
    """
    Which days each of these members came in, between two days. Used to tell
    whether somebody who had booked a class was actually in the building.
    """
    return set(
        CheckIn.objects.for_gym(gym)
        .filter(member_id__in=member_ids, checked_in_on__range=(start, end))
        .values_list("member_id", "checked_in_on")
    )


def check_ins_between(gym: Gym, start: date, end: date, name: str = ""):
    """
    Visits between two days, both included, in the order they happened.

    `name` narrows the list to members whose name contains it.
    """
    visits = (
        CheckIn.objects.for_gym(gym)
        .filter(checked_in_on__range=(start, end))
        .select_related("branch", "admitted_by", "member")
        .order_by("checked_in_at")
    )
    name = " ".join((name or "").split())
    return visits.filter(member__full_name__icontains=name) if name else visits


def check_in_count(gym: Gym, start: date, end: date) -> int:
    """Visits between two days, both included."""
    return CheckIn.objects.for_gym(gym).filter(checked_in_on__range=(start, end)).count()


def not_visiting(gym: Gym, today: date, days: int = 14):
    """
    Members with a membership valid today who have not come in for `days` days.
    These are the members most likely not to renew.

    Members who joined less than `days` days ago are left out: they have not
    had the chance yet.
    """
    since = today - timedelta(days=days)
    recent = CheckIn.objects.filter(member=OuterRef("pk"), checked_in_on__gt=since)
    return (
        member_services.members_with_valid_membership(gym, today)
        .filter(joined_on__lte=since)
        .filter(~Exists(recent))
    )


# --- Bringing a friend ------------------------------------------------------
#
# Each gym decides its own rule: a number of free guests per member per month,
# or zero, which means the friend pays the day price at reception. The rule is
# applied here, so the desk cannot give away visits the owner did not allow.


def guest_rule(gym: Gym) -> GuestRule:
    """This gym's rule, made with the default the first time it is asked for."""
    rule, _created = GuestRule.objects.get_or_create(gym=gym)
    return rule


@transaction.atomic
def set_guest_rule(*, by: StaffAssignment, free_per_month: int) -> GuestRule:
    """Managers set how many friends a member may bring free each month."""
    require_role(by, MANAGER_ROLES)
    if free_per_month < 0 or free_per_month > 31:
        raise member_services.InvalidDetails("free_per_month", "out_of_range")
    rule = guest_rule(by.gym)
    rule.free_per_month = free_per_month
    rule.updated_by = by.person
    rule.save(update_fields=["free_per_month", "updated_by", "updated_at"])
    audit.record(
        action="guest.rule_set",
        summary=f"Members may bring {free_per_month} free guest(s) a month",
        gym=by.gym,
        actor=by.person,
        target=rule,
    )
    return rule


def free_guests_left(member: Member, today: date) -> int:
    """How many free guests this member has left this calendar month."""
    allowed = guest_rule(member.gym).free_per_month
    used = GuestVisit.objects.for_gym(member.gym).filter(
        host=member, was_free=True, came_on__year=today.year, came_on__month=today.month
    )
    return max(0, allowed - used.count())


@transaction.atomic
def bring_a_friend(
    *,
    by: StaffAssignment,
    member: Member,
    guest_name: str,
    branch: Branch,
    guest_phone: str = "",
    today: date | None = None,
) -> GuestVisit:
    """
    Write down a friend a member brought in. Whether it is free follows the
    gym's own rule; when it is not, the desk charges the day price as usual.
    Raises NotAllowedIn if the member themselves may not come in today.
    """
    require_role(by, CHECK_IN_ROLES)
    if member.gym_id != by.gym_id or branch.gym_id != by.gym_id:
        raise member_services.InvalidDetails("member", "different_gym")
    guest_name = " ".join((guest_name or "").split())
    if not guest_name:
        raise member_services.InvalidDetails("guest_name", "required")
    day = today or timezone.localdate()
    assessment = assess(member, on=day)
    if not assessment.allowed:
        raise NotAllowedIn(assessment)
    phone = (guest_phone or "").strip()
    if phone:
        try:
            phone = normalize_phone(phone)
        except InvalidPhoneNumber:
            raise member_services.InvalidDetails("guest_phone", "invalid") from None
    visit = GuestVisit.objects.create(
        gym=by.gym,
        host=member,
        branch=branch,
        guest_name=guest_name,
        guest_phone=phone,
        came_on=day,
        was_free=free_guests_left(member, day) > 0,
        recorded_by=by.person,
    )
    audit.record(
        action="guest.visited",
        summary=f"{member.full_name} brought {guest_name} in",
        gym=by.gym,
        actor=by.person,
        target=visit,
        details={"free": visit.was_free},
    )
    return visit


def guests_today(gym: Gym, today: date, branch: Branch | None = None):
    """Friends brought in today, for the desk."""
    visits = GuestVisit.objects.for_gym(gym).filter(came_on=today).select_related("host", "branch")
    return visits.filter(branch=branch) if branch else visits


# --- What a member did on a visit -------------------------------------------


def choices_for(member: Member, day: date | None = None):
    """
    What this member may tick when they come in, and what pays for each one.

    A package lists the services it includes, so somebody who bought swimming
    only is not offered the gym. Anything not on this list is paid for at the
    desk like any walk-in.
    """
    return member_services.allowed_services(member, day)


@transaction.atomic
def record_activities(
    *, by: StaffAssignment, check_in: CheckIn, services_chosen
) -> list[CheckInActivity]:
    """
    Write down what a member said they were doing. Check-in roles.

    Only services their package covers are accepted. Where a service comes out
    of a book of prepaid visits, one visit is taken from the book now, so the
    count cannot drift from what was actually used.
    """
    require_role(by, CHECK_IN_ROLES)
    if check_in.gym_id != by.gym_id:
        raise PermissionDenied("That check-in belongs to a different gym.")

    allowed = {
        item.service.pk: item for item in choices_for(check_in.member, check_in.checked_in_on)
    }
    already = set(check_in.activities.values_list("service_id", flat=True))
    written = []
    for service in services_chosen:
        if service.pk in already:
            continue
        item = allowed.get(service.pk)
        if item is None:
            raise member_services.InvalidDetails("services", "not_included")
        use = None
        if item.by_ticket:
            use = member_services.spend_ticket(
                by=by,
                ticketbook=item.ticketbook,
                service=service,
                used_on=check_in.checked_in_on,
            )
        written.append(
            CheckInActivity.objects.create(
                gym=by.gym,
                check_in=check_in,
                service=service,
                service_name=service.name,
                ticket_use=use,
            )
        )
    return written


@transaction.atomic
def cancel_activity(
    *, by: StaffAssignment, activity: CheckInActivity, reason: str
) -> CheckInActivity:
    """
    Take a service off a member's visit because it was ticked by mistake.
    Check-in roles, and only on the day, like a company visit.

    A prepaid visit that was spent goes back to the member. Nothing is deleted.
    """
    require_role(by, CHECK_IN_ROLES)
    if activity.gym_id != by.gym_id:
        raise PermissionDenied("That record belongs to a different gym.")
    reason = " ".join((reason or "").split())
    if not reason:
        raise member_services.InvalidDetails("reason", "required")
    if activity.check_in.checked_in_on != timezone.localdate():
        raise member_services.InvalidDetails("activity", "too_late")
    if activity.cancelled_at is not None:
        return activity

    if activity.ticket_use_id is not None:
        member_services.cancel_ticket_use(by=by, use=activity.ticket_use, reason=reason)
    activity.cancelled_at = timezone.now()
    activity.cancelled_by = by.person
    activity.cancel_reason = reason[:200]
    activity.save(update_fields=["cancelled_at", "cancelled_by", "cancel_reason"])
    return activity


def activities_of(check_in: CheckIn) -> list[str]:
    """The services still standing on a visit, for showing in a list."""
    return [
        activity.service_name
        for activity in check_in.activities.all()
        if activity.cancelled_at is None
    ]


@transaction.atomic
def record_self_activities(
    *, gym: Gym, check_in: CheckIn, services_chosen
) -> list[CheckInActivity]:
    """
    What a member ticked for themselves at the entrance tablet.

    There is no member of staff behind this, so the rules are checked here
    rather than against a role: the check-in must belong to this gym, and only
    services the member's own package covers are accepted.
    """
    if check_in.gym_id != gym.pk:
        raise PermissionDenied("That check-in belongs to a different gym.")

    allowed = {
        item.service.pk: item for item in choices_for(check_in.member, check_in.checked_in_on)
    }
    already = set(check_in.activities.values_list("service_id", flat=True))
    written = []
    for service in services_chosen:
        if service.pk in already:
            continue
        item = allowed.get(service.pk)
        if item is None:
            raise member_services.InvalidDetails("services", "not_included")
        use = None
        if item.by_ticket:
            use = member_services.spend_ticket_at_tablet(
                gym=gym,
                ticketbook=item.ticketbook,
                service=service,
                used_on=check_in.checked_in_on,
            )
        written.append(
            CheckInActivity.objects.create(
                gym=gym,
                check_in=check_in,
                service=service,
                service_name=service.name,
                ticket_use=use,
            )
        )
    return written
