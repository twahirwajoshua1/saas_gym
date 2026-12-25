"""
Business rules for the desk and the entrance tablet.

The tablet lets people in by themselves: members with their card, company
staff with their card (whose code changes every 30 seconds) or their phone
number and PIN. Whatever the tablet cannot let through becomes a ScanProblem
that the receptionist sees under "Needs you".
"""

import hashlib
import secrets
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from urllib.parse import quote

from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import connection, transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from apps.accounts import throttle
from apps.attendance import services as attendance
from apps.attendance.models import CheckIn, CheckInMethod
from apps.audit import services as audit
from apps.billing import services as billing
from apps.classes import services as classes
from apps.classes.models import ClassSession, TrainerProfile
from apps.core import streaks, tenant_db
from apps.corporate import services as corporate
from apps.corporate.models import CorporateVisit, Employee, VisitMethod
from apps.frontdesk.models import EntranceTablet, OfflineCash, ProblemKind, ScanProblem
from apps.gyms.models import Branch, Gym, StaffAssignment
from apps.gyms.permissions import (
    CHECK_IN_ROLES,
    FRONT_DESK_ROLES,
    MANAGER_ROLES,
    require_role,
)
from apps.massage import services as massage
from apps.massage.models import MassageType
from apps.members import portal as member_portal
from apps.members import services as member_services
from apps.members.models import Member, Membership, Service, SignUp, SignUpKind
from apps.members.services import InvalidDetails
from apps.modules import services as module_services
from apps.modules.catalog import PAYMENTS_FINANCE, TRAINING_CLASSES
from apps.people.phones import InvalidPhoneNumber, normalize_phone

PAIRING_MINUTES = 15
# A tablet that has no name yet cannot be told apart from a stranger, so wrong
# codes are counted for pairing as a whole, never per network. After this many
# in a few minutes pairing pauses for 15 minutes (the same lock as sign-in).
PAIRING_KEY = "tablet-pairing"
PAIRING_WRONG_CODES = 5
PROBLEM_HOURS = 3  # problems older than this drop off the desk
STREAK_LOOKBACK = timedelta(weeks=60)


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


# --- Connecting tablets (owner / branch manager) --------------------------------


def _new_code() -> str:
    return f"{secrets.randbelow(1_000_000):06d}"


@transaction.atomic
def add_tablet(*, by: StaffAssignment, branch: Branch, name: str) -> EntranceTablet:
    require_role(by, MANAGER_ROLES)
    attendance._require_attendance(by.gym)
    if branch.gym_id != by.gym_id:
        raise PermissionDenied("That branch belongs to a different gym.")
    name = " ".join((name or "").split())[:60] or "Entrance tablet"
    tablet = EntranceTablet.objects.create(
        gym=by.gym, branch=branch, name=name, created_by=by.person
    )
    _give_code(tablet)
    audit.record(
        action="tablet.added",
        summary=f"Entrance tablet '{tablet.name}' added at {branch.name}",
        gym=by.gym,
        actor=by.person,
        target=tablet,
    )
    return tablet


def _give_code(tablet: EntranceTablet) -> None:
    tablet.pairing_code = _new_code()
    tablet.pairing_expires_at = timezone.now() + timedelta(minutes=PAIRING_MINUTES)
    tablet.save(update_fields=["pairing_code", "pairing_expires_at"])


@transaction.atomic
def new_code(*, by: StaffAssignment, tablet: EntranceTablet) -> EntranceTablet:
    """A fresh connection code, for example to connect a replacement tablet."""
    require_role(by, MANAGER_ROLES)
    if tablet.gym_id != by.gym_id:
        raise PermissionDenied("That tablet belongs to a different gym.")
    _give_code(tablet)
    return tablet


@transaction.atomic
def disconnect(*, by: StaffAssignment, tablet: EntranceTablet) -> None:
    """Disconnect a tablet at once (lost, stolen or replaced). It needs a new code to come back."""
    require_role(by, MANAGER_ROLES)
    if tablet.gym_id != by.gym_id:
        raise PermissionDenied("That tablet belongs to a different gym.")
    tablet.secret_hash = ""
    tablet.pairing_code = ""
    tablet.save(update_fields=["secret_hash", "pairing_code"])
    audit.record(
        action="tablet.disconnected",
        summary=f"Entrance tablet '{tablet.name}' was disconnected",
        gym=by.gym,
        actor=by.person,
        target=tablet,
    )


def _lookup(function: str, value: str) -> tuple[int, int] | None:
    with connection.cursor() as cursor:
        cursor.execute(f"SELECT id, gym_id FROM {function}(%s)", [value])  # noqa: S608 - fixed names
        row = cursor.fetchone()
    return (row[0], row[1]) if row else None


def pairing_paused() -> bool:
    """True while too many wrong codes have paused connecting tablets."""
    return throttle.locked_until(PAIRING_KEY) is not None


@transaction.atomic
def connect(code: str) -> tuple[EntranceTablet, str] | None:
    """The tablet types its code. Returns the tablet and the secret it must keep."""
    code = "".join(ch for ch in (code or "") if ch.isdigit())
    if throttle.locked_until(PAIRING_KEY):
        return None  # paused; even the right code waits
    if len(code) != 6:
        return None
    found = _lookup("frontdesk_tablet_for_code", code)
    if found is None:
        throttle.record_failure(PAIRING_KEY, limit=PAIRING_WRONG_CODES)
        return None
    tenant_db.set_current_gym(found[1])
    tablet = EntranceTablet.objects.select_related("gym", "branch").get(pk=found[0])
    secret = secrets.token_urlsafe(32)
    tablet.secret_hash = _hash(secret)
    tablet.paired_at = timezone.now()
    tablet.pairing_code = ""
    tablet.save(update_fields=["secret_hash", "paired_at", "pairing_code"])
    return tablet, secret


def tablet_for(secret: str | None) -> EntranceTablet | None:
    """The tablet carrying this secret, with the database switched to its gym."""
    if not secret:
        return None
    found = _lookup("frontdesk_tablet_for_secret", _hash(secret))
    if found is None:
        return None
    tenant_db.set_current_gym(found[1])
    tablet = EntranceTablet.objects.select_related("gym", "branch").get(pk=found[0])
    now = timezone.now()
    if tablet.last_seen_at is None or now - tablet.last_seen_at > timedelta(minutes=1):
        EntranceTablet.objects.filter(pk=tablet.pk).update(last_seen_at=now)
    return tablet


def tablets_for(gym: Gym):
    return EntranceTablet.objects.for_gym(gym).filter(is_active=True).select_related("branch")


# --- What the tablet shows ----------------------------------------------------------


@dataclass
class Welcome:
    first_name: str
    what: str  # e.g. "Monthly · 22 days left" or "WASAC · Gym + Sauna"
    streak: streaks.Streak
    company_line: str = ""  # e.g. "WASAC is 2nd this month"
    already: bool = False


@dataclass
class Outcome:
    """The tablet's answer to a scan."""

    kind: str  # "welcome", "choose", "choose_member", "stop", "old_code"
    welcome: Welcome | None = None
    message: str = ""
    employee: Employee | None = None
    member: Member | None = None
    services: list = field(default_factory=list)
    code: str = ""


def _first_name(full_name: str) -> str:
    return (full_name or "").split()[0] if full_name else ""


def _problem(tablet: EntranceTablet, kind: str, *, member=None, employee=None, detail=""):
    ScanProblem.objects.create(
        gym=tablet.gym,
        branch=tablet.branch,
        kind=kind,
        member=member,
        employee=employee,
        detail=detail[:200],
    )


STOP_WORDS = {
    attendance.Reason.EXPIRED: (
        ProblemKind.MEMBERSHIP_ENDED,
        "Your membership has ended. Please see reception to renew.",
    ),
    attendance.Reason.NO_MEMBERSHIP: (
        ProblemKind.NO_MEMBERSHIP,
        "You have no membership yet. Please see reception.",
    ),
    attendance.Reason.NOT_STARTED: (
        ProblemKind.NOT_STARTED,
        "Your membership has not started yet. Please see reception.",
    ),
    attendance.Reason.FROZEN: (
        ProblemKind.FROZEN,
        "Your membership is frozen. Please see reception.",
    ),
}


def member_welcome(member: Member, assessment, already=False) -> Welcome:
    today = timezone.localdate()
    days = attendance.visit_days(member, today - STREAK_LOOKBACK)
    membership = assessment.membership
    what = ""
    if membership is not None:
        what = f"{membership.package_name}"
        if assessment.days_left is not None:
            what += f" · {assessment.days_left} days left"
    return Welcome(
        first_name=_first_name(member.full_name),
        what=what,
        streak=streaks.compute(days, today),
        already=already,
    )


def employee_welcome(employee: Employee, service_names: list[str]) -> Welcome:
    today = timezone.localdate()
    days = corporate.visit_days(employee, today - STREAK_LOOKBACK)
    mine, rows = corporate.league_place(employee.company_id, today)
    line = ""
    if mine is not None and len(rows) > 1:
        line = f"{employee.company.name} is {_ordinal(mine.rank)} this month"
    return Welcome(
        first_name=_first_name(employee.full_name),
        what=f"{employee.company.name} · {' + '.join(service_names)}",
        streak=streaks.compute(days, today),
        company_line=line,
    )


def _ordinal(n: int) -> str:
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def scan(tablet: EntranceTablet, text: str) -> Outcome:
    """Someone held a card up to the tablet's camera."""
    text = (text or "").strip()
    if corporate.CARD_LINK.search(text):
        return _scan_employee(tablet, text)
    member = member_services.find_by_card_code(tablet.gym, text)
    if member is None:
        _problem(tablet, ProblemKind.UNKNOWN_CARD, detail="Scanned at the tablet")
        return Outcome(kind="stop", message="We don't know this card here. Please see reception.")
    assessment = attendance.assess(member)
    if not assessment.allowed:
        kind, words = STOP_WORDS.get(
            assessment.reason, (ProblemKind.NO_MEMBERSHIP, "Please see reception.")
        )
        _problem(tablet, kind, member=member)
        return Outcome(kind="stop", message=f"Sorry {_first_name(member.full_name)}. {words}")
    record, is_new = attendance.self_check_in(gym=tablet.gym, branch=tablet.branch, member=member)
    welcome = member_welcome(member, assessment, already=not is_new)
    if not is_new:
        return Outcome(kind="welcome", welcome=welcome)

    # What is their package good for today? One thing needs no asking; several
    # do, because the gym has to know what was actually used.
    choices = list(assessment.choices)
    if len(choices) == 1:
        attendance.record_self_activities(
            gym=tablet.gym, check_in=record, services_chosen=[choices[0].service]
        )
        return Outcome(kind="welcome", welcome=welcome)
    if len(choices) > 1:
        return Outcome(kind="choose_member", member=member, services=choices, welcome=welcome)
    return Outcome(kind="welcome", welcome=welcome)


def member_enter(tablet: EntranceTablet, member: Member, service_public_ids) -> Outcome:
    """A member ticked what they are doing on the tablet."""
    assessment = attendance.assess(member)
    if not assessment.allowed:
        return Outcome(kind="stop", message="Please see reception.")
    record = (
        CheckIn.objects.for_gym(tablet.gym)
        .filter(member=member, checked_in_on=timezone.localdate())
        .first()
    )
    if record is None:
        record, _made = attendance.self_check_in(
            gym=tablet.gym, branch=tablet.branch, member=member
        )
    wanted = {str(value) for value in service_public_ids}
    choices = list(assessment.choices)
    chosen = [item.service for item in choices if str(item.service.public_id) in wanted]
    if not chosen:
        return Outcome(
            kind="choose_member",
            member=member,
            services=choices,
            welcome=member_welcome(member, assessment, already=True),
            message="Choose at least one.",
        )
    attendance.record_self_activities(gym=tablet.gym, check_in=record, services_chosen=chosen)
    return Outcome(kind="welcome", welcome=member_welcome(member, assessment, already=False))


def _employee_allowed(tablet: EntranceTablet, employee: Employee) -> Outcome | None:
    try:
        corporate.check_employee(tablet.gym, employee, tablet.branch)
    except InvalidDetails as error:
        kind = ProblemKind.NOT_ON_LIST if error.reason == "removed" else ProblemKind.NO_CONTRACT
        _problem(tablet, kind, employee=employee)
        return Outcome(
            kind="stop",
            message=f"Sorry {_first_name(employee.full_name)}. Please see reception.",
        )
    return None


def _scan_employee(tablet: EntranceTablet, text: str) -> Outcome:
    match = corporate.CARD_LINK.search(text)
    employee = (
        Employee.objects.filter(card_token=match.group(1))
        .select_related("person", "company")
        .first()
    )
    if employee is None:
        _problem(tablet, ProblemKind.UNKNOWN_CARD, detail="Company card not recognised here")
        return Outcome(kind="stop", message="We don't know this card here. Please see reception.")
    stop = _employee_allowed(tablet, employee)
    if stop is not None:
        return stop
    code = match.group(2) or ""
    if not corporate.code_is_fresh(employee, code):
        return Outcome(
            kind="old_code",
            message="Please open your card on your phone and scan again, or use your PIN.",
        )
    return _choose_or_enter(tablet, employee, code=code)


def _choose_or_enter(tablet: EntranceTablet, employee: Employee, *, code="", pin="") -> Outcome:
    covered = corporate.check_employee(tablet.gym, employee, tablet.branch)
    already = (
        CorporateVisit.objects.for_gym(tablet.gym)
        .filter(employee=employee, checked_in_on=timezone.localdate())
        .exists()
    )
    if len(covered) == 1 or already:
        names = [covered[0]["service"].name] if covered and not already else []
        if already:
            return Outcome(
                kind="welcome",
                welcome=employee_welcome(employee, ["already in today"]),
            )
        return employee_enter(
            tablet, employee, [covered[0]["service"].public_id], code=code, pin=pin, names=names
        )
    return Outcome(kind="choose", employee=employee, services=covered, code=code)


def employee_enter(tablet, employee, service_public_ids, *, code="", pin="", names=None) -> Outcome:
    """The employee picked their services (or there was only one)."""
    covered = {
        c["service"].public_id: c["service"]
        for c in corporate.check_employee(tablet.gym, employee, tablet.branch)
    }
    chosen = [covered[p] for p in service_public_ids if p in covered]
    if not chosen:
        return Outcome(
            kind="choose",
            employee=employee,
            services=list({"service": s, "price": None} for s in covered.values()),
            code=code,
            message="Choose at least one.",
        )
    try:
        corporate.self_check_in_employee(
            gym=tablet.gym,
            branch=tablet.branch,
            employee=employee,
            service_ids=[s.id for s in chosen],
            phone_code_ok=corporate.code_is_fresh(employee, code),
            pin=pin,
        )
    except corporate.PinLocked:
        _problem(tablet, ProblemKind.PIN_LOCKED, employee=employee)
        return Outcome(kind="stop", message="Too many wrong PINs. Please see reception.")
    except corporate.NeedsProof:
        return Outcome(
            kind="old_code", message="Please open your card on your phone and scan again."
        )
    except InvalidDetails as error:
        if error.field == "pin":
            return Outcome(
                kind="stop", message="That PIN is not right. Try again or see reception."
            )
        return Outcome(kind="stop", message="Please see reception.")
    return Outcome(
        kind="welcome", welcome=employee_welcome(employee, names or [s.name for s in chosen])
    )


def employee_by_phone(tablet: EntranceTablet, phone: str) -> Employee | None:
    """For the PIN keypad: the company employee with this phone (visible to this gym)."""
    try:
        phone = normalize_phone(phone)
    except InvalidPhoneNumber:
        return None
    return (
        Employee.objects.filter(person__phone=phone, is_active=True)
        .select_related("person", "company")
        .first()
    )


def pin_entry(tablet: EntranceTablet, phone: str, pin: str) -> Outcome:
    employee = employee_by_phone(tablet, phone)
    if employee is None:
        return Outcome(
            kind="stop", message="We couldn't find that phone number. Please see reception."
        )
    stop = _employee_allowed(tablet, employee)
    if stop is not None:
        return stop
    if not employee.has_pin:
        return Outcome(kind="stop", message="You have no PIN yet. Please see reception.")
    covered = corporate.check_employee(tablet.gym, employee, tablet.branch)
    if len(covered) == 1:
        return employee_enter(tablet, employee, [covered[0]["service"].public_id], pin=pin)
    # Check the PIN now, so a wrong one is refused before choosing services.
    try:
        if not corporate._check_pin(tablet.gym, employee, pin):
            return Outcome(
                kind="stop", message="That PIN is not right. Try again or see reception."
            )
    except corporate.PinLocked:
        _problem(tablet, ProblemKind.PIN_LOCKED, employee=employee)
        return Outcome(kind="stop", message="Too many wrong PINs. Please see reception.")
    return Outcome(kind="choose", employee=employee, services=covered, code="", message="")


# --- The desk -------------------------------------------------------------------------


def open_problems(gym: Gym, branch: Branch | None = None):
    since = timezone.now() - timedelta(hours=PROBLEM_HOURS)
    problems = (
        ScanProblem.objects.for_gym(gym)
        .filter(resolved_at__isnull=True, created_at__gte=since)
        .select_related("member", "employee__person", "employee__company", "branch")
    )
    return problems.filter(branch=branch) if branch else problems


@transaction.atomic
def resolve(*, by: StaffAssignment, problem: ScanProblem) -> None:
    require_role(by, CHECK_IN_ROLES)
    if problem.gym_id != by.gym_id:
        raise PermissionDenied("That belongs to a different gym.")
    if problem.resolved_at is None:
        problem.resolved_at, problem.resolved_by = timezone.now(), by.person
        problem.save(update_fields=["resolved_at", "resolved_by"])


@dataclass
class Arrival:
    at: object
    name: str
    detail: str
    via: str  # "Tablet", "Desk", "PIN"
    # Set for a company visit, so the desk can open it and fix a wrong service
    # on the same day. Member check-ins are not corrected this way.
    visit_id: object = None
    # Set for a member, so the live list can show their photo.
    member_id: object = None
    member_pk: int | None = None
    photo: bool = False
    # For the desk's pop-ups: a key that stays the same between refreshes, and
    # whether the person checked themselves in (tablet, printed code, door).
    key: str = ""
    by_self: bool = False


VIA = {
    CheckInMethod.PRINTED: "Own phone",
    CheckInMethod.DOOR: "Own phone",
    CheckInMethod.TABLET: "Tablet",
    CheckInMethod.QR: "Desk",
    CheckInMethod.MANUAL: "Desk",
    VisitMethod.TABLET: "Tablet",
    VisitMethod.PIN: "PIN",
    VisitMethod.PHONE: "Desk",
    VisitMethod.STAFF: "Desk",
}


def arrivals(gym: Gym, day: date, branch: Branch | None = None, limit: int = 12) -> list[Arrival]:
    """Members and company staff who came in today, newest first."""
    members = (
        CheckIn.objects.for_gym(gym)
        .filter(checked_in_on=day)
        .select_related("member", "membership")
        .prefetch_related("activities")
    )
    company = (
        CorporateVisit.objects.for_gym(gym)
        .filter(checked_in_on=day)
        .select_related("employee__person", "company")
        .prefetch_related("activities")
    )
    if branch is not None:
        members, company = members.filter(branch=branch), company.filter(branch=branch)
    rows = [
        Arrival(
            at=c.checked_in_at,
            name=c.member.full_name,
            detail=" · ".join(
                part
                for part in (
                    c.membership.package_name if c.membership_id else "",
                    " + ".join(
                        a.service_name for a in c.activities.all() if a.cancelled_at is None
                    ),
                )
                if part
            ),
            via=VIA.get(c.method, "Desk"),
            member_id=c.member.public_id,
            member_pk=c.member_id,
            key=f"m{c.pk}",
            by_self=c.method in SELF_CHECK_IN,
        )
        for c in members.order_by("-checked_in_at")[:limit]
    ]
    rows += [
        Arrival(
            at=v.checked_in_at,
            name=v.employee.full_name,
            detail=f"{v.company.name} · "
            + " + ".join(a.service_name for a in v.activities.all() if a.cancelled_at is None),
            via=VIA.get(v.method, "Desk"),
            visit_id=v.public_id,
            key=f"v{v.pk}",
            by_self=v.method == VisitMethod.TABLET,
        )
        for v in company.order_by("-checked_in_at")[:limit]
    ]
    rows.sort(key=lambda r: r.at, reverse=True)
    rows = rows[:limit]
    pks = [r.member_pk for r in rows if r.member_pk]
    with_photos = member_portal.members_with_photos(gym, pks)
    for row in rows:
        row.photo = row.member_pk in with_photos
    return rows


SELF_CHECK_IN = (CheckInMethod.TABLET, CheckInMethod.PRINTED, CheckInMethod.DOOR)


def needs_you_count(*, problems, signups, massage_requests, member_requests) -> int:
    """
    The "Need you now" figure: everything in the "Needs you" list under it, so
    the number and the list always agree (decision 0053, question 38).
    """
    return (
        len(problems)
        + len(signups)
        + len(massage_requests)
        + len(member_requests.get("payments", ()))
        + len(member_requests.get("phones", ()))
        + len(member_requests.get("messages", ()))
        + len(member_requests.get("photos", ()))
    )


def ending_soon_count(gym: Gym, today: date) -> int:
    """Memberships that end within a week and have not been renewed."""
    return member_services.ending_soon(gym, today, REMINDER_DAYS).count()


def counts_today(gym: Gym, day: date, branch: Branch | None = None) -> dict:
    members = CheckIn.objects.for_gym(gym).filter(checked_in_on=day)
    company = CorporateVisit.objects.for_gym(gym).filter(checked_in_on=day)
    if branch is not None:
        members, company = members.filter(branch=branch), company.filter(branch=branch)
    total = members.count() + company.count()
    by_tablet = (
        members.filter(method__in=SELF_CHECK_IN).count()
        + company.filter(method=VisitMethod.TABLET).count()
    )
    return {"total": total, "tablet": by_tablet}


# --- Messages the desk sends ------------------------------------------------
#
# The gym sends from its own phone, through WhatsApp or the phone's SMS app.
# We only write the message and open the right app; nothing is sent by us and
# no message is stored. That keeps the gym's own number as the sender, which is
# what members recognise, and costs the gym nothing extra.

REMINDER_DAYS = 7  # a membership ending within a week
QUIET_AFTER_DAYS = 3  # not seen for three days
QUIET_BEFORE_DAYS = 7  # but seen within the last week
WIN_BACK_AFTER_DAYS = 3  # a membership that ended at least three days ago
WIN_BACK_WITHIN_DAYS = 30  # and not more than a month ago


@dataclass(frozen=True)
class Reminder:
    """One member to reach out to, with the message already written."""

    member: Member
    phone: str
    reason: str  # "ending", "birthday", "lapsed" or "quiet"
    detail: str  # what the desk sees under the name
    message: str

    @property
    def whatsapp_url(self) -> str:
        return f"https://wa.me/{self.phone.lstrip('+')}?text={quote(self.message)}"

    @property
    def sms_url(self) -> str:
        return f"sms:{self.phone}?body={quote(self.message)}"

    @property
    def call_url(self) -> str:
        return f"tel:{self.phone}"


def _contacted_today(gym: Gym, today: date) -> set[int]:
    """Members somebody already messaged or called today: they leave the list."""
    from apps.coins.models import MessageTap

    start = timezone.make_aware(datetime.combine(today, datetime.min.time()))
    return set(
        MessageTap.objects.for_gym(gym).filter(at__gte=start).values_list("member_id", flat=True)
    )


def birthdays_today(gym: Gym, today: date):
    """Members with a valid membership whose birthday is today."""
    return (
        member_services.members_with_valid_membership(gym, today)
        .filter(date_of_birth__month=today.month, date_of_birth__day=today.day)
        .select_related("person")
        .order_by("full_name")
    )


def reminders(gym: Gym, today: date, limit: int | None = 6) -> list[Reminder]:
    """
    Who the desk should reach today, in this order: memberships about to end,
    birthdays, people whose membership ended recently (to win them back), and
    members who have gone quiet. Somebody already messaged or called today is
    left out. The text is a starting point; staff change it in WhatsApp.
    """
    done = _contacted_today(gym, today)
    seen: set[int] = set()
    out: list[Reminder] = []

    def add(member, reason, detail, message):
        if member.id in done or member.id in seen:
            return
        seen.add(member.id)
        out.append(Reminder(member, member.person.phone, reason, detail, message))

    for membership in member_services.ending_soon(gym, today, REMINDER_DAYS):
        member = membership.member
        days = (membership.end_date - today).days
        when = "today" if days == 0 else ("tomorrow" if days == 1 else f"in {days} days")
        add(
            member,
            "ending",
            f"{membership.package_name} ends {when}",
            f"Muraho {_first_name(member.full_name)}, your {membership.package_name} at "
            f"{gym.name} ends on {membership.end_date:%d/%m}. "
            f"Renew at reception and keep your streak going.",
        )
    for member in birthdays_today(gym, today):
        add(
            member,
            "birthday",
            "birthday today",
            f"Isabukuru nziza {_first_name(member.full_name)}! Happy birthday from everyone "
            f"at {gym.name}. Come and celebrate with a workout today.",
        )
    win_back = member_services.lapsed(gym, today, WIN_BACK_WITHIN_DAYS).filter(
        end_date__lte=today - timedelta(days=WIN_BACK_AFTER_DAYS)
    )
    for membership in win_back:
        member = membership.member
        add(
            member,
            "lapsed",
            f"{membership.package_name} ended on {membership.end_date:%d %b}",
            f"Muraho {_first_name(member.full_name)}, we miss you at {gym.name}! "
            f"Come back this week: renew at reception and pick up where you left off.",
        )
    quiet = attendance.quiet_members(gym, today, QUIET_AFTER_DAYS, QUIET_BEFORE_DAYS)
    for member in quiet:
        add(
            member,
            "quiet",
            "not seen for a few days",
            f"Muraho {_first_name(member.full_name)}, we have missed you at "
            f"{gym.name}. Come back this week and keep your streak going.",
        )
        if limit is not None and len(out) >= limit * 3:
            break
    return out if limit is None else out[:limit]


def reminders_count(gym: Gym, today: date) -> int:
    return len(reminders(gym, today, limit=None))


# --- The desk's list of everyone ---------------------------------------------

# Who the list shows. "individuals" are the gym's own members; "staff" are
# people whose company pays. A company's public_id narrows it to that company.
EVERYONE = "everyone"
INDIVIDUALS = "individuals"
COMPANY_STAFF = "staff"


@dataclass(frozen=True)
class DeskPerson:
    """
    One line of the desk's list of people.

    It is either a member of this gym, or a member of staff at a company that
    has a contract with it. The two are shown side by side, because at the
    desk they are both just somebody standing in front of you.
    """

    name: str
    phone: str
    member: Member | None = None
    membership: Membership | None = None
    is_active: bool = False
    days_left: int = 0
    employee: Employee | None = None
    company_name: str = ""
    covered_until: date | None = None

    @property
    def from_a_company(self) -> bool:
        return self.employee is not None


def _staff_of_companies(gym: Gym, query: str, group: str):
    """Company employees this gym may see, narrowed to one company if asked."""
    company = None
    if group not in (EVERYONE, COMPANY_STAFF):
        company = corporate.companies_with_contracts(gym).filter(public_id=group).first()
        if company is None:
            return Employee.objects.none()
    return corporate.search_employees(gym, query, company=company)


def people_page(
    gym: Gym,
    *,
    query: str = "",
    state: str = "",
    group: str = EVERYONE,
    page_number=None,
    per_page: int = 25,
):
    """
    One page of everyone the desk deals with: the gym's members and the staff
    of its companies, together, in name order.

    Narrowing by membership (active, ending soon, ended recently) leaves out
    company staff, because their company's contract covers them, not a
    membership of their own.
    """
    today = timezone.localdate()
    members = member_services.search_members(gym, query)
    if state in member_services.MEMBER_STATES:
        members = member_services.narrow_members(gym, members, state, today)

    show_members = group in (EVERYONE, INDIVIDUALS)
    show_staff = group != INDIVIDUALS and not state

    # Only the name and the key are read for everybody; the rest is read for
    # the twenty-five people actually shown.
    index: list[tuple[str, str, int]] = []
    if show_members:
        index += [(name, "member", pk) for pk, name in members.values_list("id", "full_name")]
    if show_staff:
        index += [
            (name, "staff", pk)
            for pk, name in _staff_of_companies(gym, query, group).values_list(
                "id", "person__full_name"
            )
        ]
    index.sort(key=lambda row: (row[0].lower(), row[1]))

    page = Paginator(index, per_page).get_page(page_number)
    return page, _fill_in(gym, list(page.object_list), today)


def _fill_in(gym: Gym, index: list[tuple[str, str, int]], today: date) -> list[DeskPerson]:
    """Read the full records for one page of the list."""
    member_ids = [pk for _, kind, pk in index if kind == "member"]
    staff_ids = [pk for _, kind, pk in index if kind == "staff"]

    members = {
        member.pk: member
        for member in Member.objects.for_gym(gym)
        .filter(pk__in=member_ids)
        .select_related("person", "branch")
    }
    statuses = {
        status.member.pk: status for status in member_services.status_for(members.values(), today)
    }
    employees = {
        employee.pk: employee
        for employee in Employee.objects.filter(pk__in=staff_ids).select_related(
            "person", "company"
        )
    }
    covered = corporate.contract_end_dates(gym, [e.company_id for e in employees.values()])

    rows = []
    for _name, kind, pk in index:
        if kind == "member" and pk in members:
            status = statuses[pk]
            rows.append(
                DeskPerson(
                    name=status.member.full_name,
                    phone=status.member.person.phone,
                    member=status.member,
                    membership=status.membership,
                    is_active=status.is_active,
                    days_left=status.days_left,
                )
            )
        elif kind == "staff" and pk in employees:
            employee = employees[pk]
            rows.append(
                DeskPerson(
                    name=employee.person.full_name,
                    phone=employee.person.phone,
                    employee=employee,
                    company_name=employee.company.name,
                    covered_until=covered.get(employee.company_id),
                )
            )
    return rows


# --- Reminders for what starts in a few minutes ------------------------------


@dataclass(frozen=True)
class Soon:
    """
    Something about to start, with the message already written.

    The system sends nothing by itself: the receptionist presses a button that
    opens WhatsApp or a text message on the gym's own phone, with the words
    ready. That is the honest version until a gym connects a message provider.
    """

    at: str
    what: str
    staff_name: str
    staff_phone: str
    client_name: str
    client_phone: str
    minutes_away: int

    def _link(self, phone: str, text: str, *, sms: bool) -> str:
        digits = "".join(ch for ch in phone if ch.isdigit())
        if sms:
            return f"sms:+{digits}?&body={quote(text)}"
        return f"https://wa.me/{digits}?text={quote(text)}"

    def _for_staff(self) -> str:
        return (
            f"Reminder: {self.what} with {self.client_name} at {self.at}, "
            f"in {self.minutes_away} minutes."
        )

    def _for_client(self) -> str:
        return (
            f"Reminder: your {self.what} with {self.staff_name} is at {self.at}, "
            f"in {self.minutes_away} minutes."
        )

    @property
    def whatsapp_staff(self) -> str:
        return self._link(self.staff_phone, self._for_staff(), sms=False)

    @property
    def sms_staff(self) -> str:
        return self._link(self.staff_phone, self._for_staff(), sms=True)

    @property
    def whatsapp_client(self) -> str:
        return self._link(self.client_phone, self._for_client(), sms=False)

    @property
    def sms_client(self) -> str:
        return self._link(self.client_phone, self._for_client(), sms=True)


def starting_soon(gym: Gym, *, within_minutes: int | None = None) -> list[Soon]:
    """Massages and one-to-one sessions about to start, soonest first."""
    now = timezone.localtime()
    rows = []
    for booking in massage.starting_soon(gym, within_minutes=within_minutes):
        away = (
            datetime.combine(booking.held_on, booking.starts_at) - now.replace(tzinfo=None)
        ).total_seconds() // 60
        rows.append(
            Soon(
                at=f"{booking.starts_at:%H:%M}",
                what=booking.type_name,
                staff_name=booking.masseuse.staff.person.full_name,
                staff_phone=booking.masseuse.staff.person.phone,
                client_name=booking.person.full_name,
                client_phone=booking.person.phone,
                minutes_away=max(int(away), 0),
            )
        )
    return rows


# --- Selling at the door ------------------------------------------------------


@dataclass(frozen=True)
class DoorSale:
    """What came out of a sale at the desk to somebody off the street."""

    member: Member
    invoice: object
    payment: object
    is_new: bool
    booking: object | None = None


def door_services(gym: Gym):
    """
    What can be sold one visit at a time: a sauna, a swim, a day in the gym.

    Massages are not here. They need a masseuse and a time, so they are sold
    through `book_a_massage_at_the_door`.
    """
    massage_service_ids = [
        massage_type.service_id for massage_type in massage.types_for(gym, active_only=False)
    ]
    return (
        Service.objects.for_gym(gym)
        .filter(is_active=True)
        .exclude(pk__in=massage_service_ids)
        .order_by("name")
    )


def _door_member(*, by: StaffAssignment, full_name: str, phone: str, branch: Branch | None):
    """
    The person at the desk, as a member of this gym.

    Somebody buying a single sauna is not signing up for anything, but the gym
    still needs a name against the receipt, and the money has to belong to
    somebody for the books to balance. So a plain record is kept: a name and a
    phone number, no membership. They are counted in none of the membership
    lists, and if they come back the same record is used again, so the desk can
    see they are a regular and offer them a package.
    """
    try:
        standard_phone = normalize_phone(phone)
    except InvalidPhoneNumber:
        raise InvalidDetails("phone", "invalid") from None

    known = Member.objects.for_gym(by.gym).filter(person__phone=standard_phone).first()
    if known is not None:
        return known, False
    member = member_services.register_member(
        by=by,
        phone=standard_phone,
        details=member_services.MemberDetails(full_name=full_name, branch=branch),
    )
    return member, True


@transaction.atomic
def sell_at_the_door(
    *,
    by: StaffAssignment,
    full_name: str,
    phone: str,
    service: Service,
    quantity: int = 1,
    method: str,
    idempotency_key,
    branch: Branch | None = None,
) -> DoorSale:
    """
    Sell a single visit to somebody who has walked in. Front-desk roles.

    The whole amount is taken now. Nobody walks out of the door owing for a
    sauna they have already had, so there is no part payment here and nothing
    to chase afterwards.
    """
    require_role(by, FRONT_DESK_ROLES)
    member, is_new = _door_member(by=by, full_name=full_name, phone=phone, branch=branch)
    sale = billing.sell_sessions(
        by=by,
        member=member,
        service=service,
        quantity=quantity,
        idempotency_key=idempotency_key,
        payment=billing.PaymentInput(method=method),
    )
    return DoorSale(member=member, invoice=sale.invoice, payment=sale.payment, is_new=is_new)


@transaction.atomic
def book_a_massage_at_the_door(
    *,
    by: StaffAssignment,
    full_name: str,
    phone: str,
    massage_type,
    masseuse,
    branch: Branch,
    day: date,
    at,
    method: str,
    idempotency_key,
) -> DoorSale:
    """
    Book a walk-in into a massage and take the money now. Front-desk roles.

    A booked time is a masseuse sitting waiting, so a walk-in pays when the
    time is taken. There is then nothing to chase and no empty hour.

    If the time has gone between the desk reading it off the screen and
    pressing the button, nothing is saved and InvalidDetails("starts_at",
    "taken") says so, so the desk can offer another time rather than take
    money for a massage that cannot happen.
    """
    require_role(by, FRONT_DESK_ROLES)
    member, is_new = _door_member(by=by, full_name=full_name, phone=phone, branch=branch)
    booking = massage.book(
        by=by,
        massage_type=massage_type,
        masseuse=masseuse,
        branch=branch,
        day=day,
        at=at,
        person=member.person,
        member=member,
    )
    sale = billing.sell_sessions(
        by=by,
        member=member,
        service=massage.service_of(massage_type),
        quantity=1,
        idempotency_key=idempotency_key,
        payment=billing.PaymentInput(method=method),
    )
    return DoorSale(
        member=member,
        invoice=sale.invoice,
        payment=sale.payment,
        is_new=is_new,
        booking=booking,
    )


# --- Somebody who signed up on their phone, at the desk ---------------------


@dataclass(frozen=True)
class AcceptedSignUp:
    """What accepting a phone sign-up did: who, what was sold, and the money."""

    member: Member
    invoice: object
    payment: object
    label: str
    is_new_member: bool
    booking: object | None = None


@transaction.atomic
def accept_signup(
    *,
    by: StaffAssignment,
    signup: SignUp,
    branch: Branch | None,
    method: str,
    amount_rwf: int | None,
    idempotency_key,
    package_ref=None,
) -> AcceptedSignUp:
    """
    The receptionist has the money. Front-desk roles.

    One step does all of it, so nothing is half done if the desk is called
    away: the person becomes a member (or is matched to the record they
    already have, by phone), what they asked for is sold, and the payment is
    written down. For a package `amount_rwf` may be less than the price (part
    payment); a day pass, a massage or a class place is always paid in full.
    """
    require_role(by, FRONT_DESK_ROLES)
    chosen = signup.package
    if signup.kind == SignUpKind.PACKAGE and chosen is None:
        # They chose "decide at reception": the receptionist picks with them.
        chosen = member_services.packages_on_sale(by.gym).filter(public_id=package_ref).first()
        if chosen is None:
            raise InvalidDetails("package", "required")
    already = Member.objects.for_gym(by.gym).filter(person__phone=signup.phone).exists()
    member = member_services.register_from_signup(by=by, signup=signup, branch=branch)
    if signup.kind == SignUpKind.PACKAGE:
        sale = billing.sell_package(
            by=by,
            member=member,
            package=chosen,
            start_date=timezone.localdate(),
            idempotency_key=idempotency_key,
            payment=billing.PaymentInput(method=method, amount_rwf=amount_rwf),
            # An offer that was on when they signed up still counts at the desk.
            promotion_day=timezone.localtime(signup.created_at).date(),
        )
        return AcceptedSignUp(
            member=member,
            invoice=sale.invoice,
            payment=sale.payment,
            label=sale.package_name,
            is_new_member=not already,
        )
    if signup.kind == SignUpKind.DAY_PASS:
        sold = billing.sell_sessions(
            by=by,
            member=member,
            service=signup.service,
            quantity=1,
            idempotency_key=idempotency_key,
            payment=billing.PaymentInput(method=method),
        )
        return AcceptedSignUp(
            member=member,
            invoice=sold.invoice,
            payment=sold.payment,
            label=signup.package_name,
            is_new_member=not already,
        )
    if signup.kind == SignUpKind.MASSAGE:
        kind = MassageType.objects.for_gym(by.gym).filter(public_id=signup.what_ref).first()
        masseuse = TrainerProfile.objects.for_gym(by.gym).filter(public_id=signup.who_ref).first()
        if kind is None or masseuse is None or signup.branch is None:
            raise InvalidDetails("signup", "massage_gone")
        booking = massage.book(
            by=by,
            massage_type=kind,
            masseuse=masseuse,
            branch=signup.branch,
            day=signup.held_on,
            at=signup.starts_at,
            person=member.person,
            member=member,
            ignore_signup=signup,
        )
        sold = billing.sell_sessions(
            by=by,
            member=member,
            service=massage.service_of(kind),
            quantity=1,
            idempotency_key=idempotency_key,
            payment=billing.PaymentInput(method=method),
        )
        return AcceptedSignUp(
            member=member,
            invoice=sold.invoice,
            payment=sold.payment,
            label=signup.package_name,
            is_new_member=not already,
            booking=booking,
        )
    if signup.kind == SignUpKind.CLASS_PLACE:
        session = ClassSession.objects.for_gym(by.gym).filter(public_id=signup.what_ref).first()
        if session is None or signup.service is None:
            raise InvalidDetails("signup", "class_gone")
        sold = billing.sell_sessions(
            by=by,
            member=member,
            service=signup.service,
            quantity=1,
            idempotency_key=idempotency_key,
            payment=billing.PaymentInput(method=method),
        )
        # They paid for this place: it is theirs even if the class filled up
        # meanwhile (reception can always let in somebody who has come).
        booking = classes.add_at_the_door(by=by, member=member, session=session)
        return AcceptedSignUp(
            member=member,
            invoice=sold.invoice,
            payment=sold.payment,
            label=signup.package_name,
            is_new_member=not already,
            booking=booking,
        )
    raise InvalidDetails("signup", "unknown_kind")


# --- Handing the desk over ----------------------------------------------------


@dataclass(frozen=True)
class Handover:
    """
    Work that is still open when somebody goes home.

    Closing a shift does not finish any of it. It stays on the desk's home page
    for whoever is on next, who can pick it up where it was left. This list is
    shown before the close so nothing is handed over silently.
    """

    signups: list
    massage_requests: list
    part_paid: list

    @property
    def count(self) -> int:
        return len(self.signups) + len(self.massage_requests) + len(self.part_paid)

    @property
    def anything_open(self) -> bool:
        return self.count > 0

    @property
    def owed_rwf(self) -> int:
        return sum(invoice.owed_rwf for invoice in self.part_paid)


def handover(gym: Gym, branch: Branch | None = None) -> Handover:
    """What the next person on the desk will find waiting."""
    today = timezone.localdate()
    signups = list(member_services.waiting_signups(gym))
    requests = []
    if module_services.is_enabled(gym, TRAINING_CLASSES):
        requests = list(massage.waiting_for_the_gym(gym, branch))
    part_paid = []
    if module_services.is_enabled(gym, PAYMENTS_FINANCE):
        part_paid = [
            invoice for invoice in billing.unpaid_invoices(gym) if invoice.issued_on == today
        ]
    return Handover(signups=signups, massage_requests=requests, part_paid=part_paid)


def close_shift(
    *, by: StaffAssignment, branch: Branch | None = None, counted_cash_rwf: int | None = None
):
    """
    Close the shift and count what is being handed on. Front-desk roles.

    Nothing open is closed, cancelled or written off here. The desk is warned
    about it first, and then the shift closes whatever the answer: somebody
    going home at seven cannot be kept there by a massage request nobody has
    answered. The counts go on the closed shift so the owner can see what each
    shift passed to the next.
    """
    require_role(by, FRONT_DESK_ROLES)
    open_now = handover(by.gym, branch)
    return billing.close_shift(
        by=by,
        counted_cash_rwf=counted_cash_rwf,
        left_open=billing.LeftOpen(
            signups=len(open_now.signups),
            massages=len(open_now.massage_requests),
            part_paid=len(open_now.part_paid),
        ),
    )


def record_self_scan_problem(
    *, gym, branch, kind: str, member=None, detail: str = ""
) -> ScanProblem:
    """A member who scanned the gym's code with their own phone was turned away."""
    return ScanProblem.objects.create(
        gym=gym, branch=branch, kind=kind, member=member, detail=detail[:200]
    )


# --- The door log (decision 0071) ------------------------------------------------


@dataclass(frozen=True)
class DoorEvent:
    at: datetime
    name: str
    let_in: bool
    how: str
    by: str = ""
    branch: str = ""


def door_log(gym: Gym, day: date, branch: Branch | None = None) -> list[DoorEvent]:
    """
    Everybody who came through the door on a day, and everybody who was turned
    away, newest first: members, company staff and refused scans together.
    Read from the check-ins and problems the gym already records.
    """
    where = {"branch": branch} if branch else {}
    events = [
        DoorEvent(
            c.checked_in_at,
            c.member.full_name,
            True,
            c.get_method_display(),
            c.admitted_by.full_name if c.admitted_by else "",
            c.branch.name,
        )
        for c in CheckIn.objects.for_gym(gym)
        .filter(checked_in_on=day, **where)
        .select_related("member", "admitted_by", "branch")
    ]
    events += [
        DoorEvent(
            v.checked_in_at,
            f"{v.employee.full_name} ({v.company.name})",
            True,
            v.get_method_display(),
            v.admitted_by.full_name if v.admitted_by else "",
            v.branch.name,
        )
        for v in CorporateVisit.objects.for_gym(gym)
        .filter(checked_in_on=day, **where)
        .select_related("employee__person", "company", "admitted_by", "branch")
    ]
    start = timezone.make_aware(datetime.combine(day, datetime.min.time()))
    events += [
        DoorEvent(
            p.created_at,
            p.member.full_name if p.member else (p.employee.full_name if p.employee else "—"),
            False,
            p.get_kind_display() + (f": {p.detail}" if p.detail else ""),
            "",
            p.branch.name,
        )
        for p in ScanProblem.objects.for_gym(gym)
        .filter(created_at__gte=start, created_at__lt=start + timedelta(days=1), **where)
        .select_related("member", "employee__person", "branch")
    ]
    return sorted(events, key=lambda e: e.at, reverse=True)


# --- Working without internet (decision 0072) ---------------------------------------

OFFLINE_LIST_DAYS = 3  # memberships ending within this many days stay on the offline list


def offline_list(gym: Gym, today: date) -> list[dict]:
    """
    What the desk keeps on the computer for when the internet goes down: each
    member who may come in over the next days, with the last day they are valid.
    Only names, phone endings and dates: nothing more is needed at the door.
    """
    rows = {}
    memberships = (
        Membership.objects.for_gym(gym)
        .filter(
            cancelled_at__isnull=True, start_date__lte=today + timedelta(days=OFFLINE_LIST_DAYS)
        )
        .filter(end_date__gte=today - timedelta(days=OFFLINE_LIST_DAYS))
        .select_related("member__person")
    )
    for m in memberships:
        row = rows.setdefault(
            m.member.public_id,
            {
                "id": str(m.member.public_id),
                "name": m.member.full_name,
                "phone": m.member.person.phone[-4:],
                "until": m.end_date.isoformat(),
                "from": m.start_date.isoformat(),
                "package": m.package_name,
            },
        )
        if m.end_date.isoformat() > row["until"]:
            row.update(until=m.end_date.isoformat(), package=m.package_name)
    return sorted(rows.values(), key=lambda r: r["name"].lower())


@dataclass
class SyncResult:
    checked_in: int = 0
    already: int = 0
    refused: list[str] = field(default_factory=list)
    cash: int = 0


def sync_offline(*, by: StaffAssignment, items: list[dict]) -> SyncResult:
    """
    The check-ins and cash written down while offline, sent when the internet is
    back. Each item: {"kind": "in"|"cash", "member": public_id, "at": ISO time,
    "key": uuid, and for cash "amount", "note"}. Sending the same items again
    changes nothing.
    """
    require_role(by, CHECK_IN_ROLES)
    result = SyncResult()
    for item in items[:500]:
        member = (
            Member.objects.for_gym(by.gym)
            .filter(public_id=_uuid_or_none(item.get("member")))
            .first()
        )
        at = _parse_time(item.get("at"))
        if member is None or at is None:
            continue
        if item.get("kind") == "in":
            outcome = attendance.check_in_from_queue(by=by, member=member, at=at)
            if outcome == "new":
                result.checked_in += 1
            elif outcome == "already":
                result.already += 1
            else:
                result.refused.append(member.full_name)
        elif item.get("kind") == "cash":
            key = _uuid_or_none(item.get("key"))
            try:
                amount = int(item.get("amount"))
            except (TypeError, ValueError):
                continue
            if key is None or not 0 < amount <= 5_000_000:
                continue
            _, made = OfflineCash.objects.get_or_create(
                client_key=key,
                defaults={
                    "gym": by.gym,
                    "member": member,
                    "amount_rwf": amount,
                    "note": str(item.get("note") or "")[:200],
                    "taken_at": at,
                    "taken_by": by.person,
                },
            )
            result.cash += int(made)
    return result


def _uuid_or_none(value):
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError):
        return None


def _parse_time(value):
    moment = parse_datetime(str(value or ""))
    if moment is None:
        return None
    return moment if timezone.is_aware(moment) else timezone.make_aware(moment)


def offline_cash_to_record(gym: Gym):
    return (
        OfflineCash.objects.for_gym(gym)
        .filter(recorded_at__isnull=True)
        .select_related("member", "taken_by")
    )


def mark_cash_recorded(*, by: StaffAssignment, cash: OfflineCash) -> OfflineCash:
    """Reception recorded it as a real payment, with its receipt."""
    require_role(by, FRONT_DESK_ROLES)
    if cash.gym_id != by.gym_id:
        raise PermissionDenied("That belongs to a different gym.")
    cash.recorded_at, cash.recorded_by = timezone.now(), by.person
    cash.save(update_fields=["recorded_at", "recorded_by"])
    return cash
