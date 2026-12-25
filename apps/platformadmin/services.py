"""
Business rules for running the platform: registering gyms with their owner,
switching applications on and off, and suspending a gym.

Only platform staff (`is_staff`) may do these things. Their pages work across
all gyms on purpose: they are a recorded bypass of tenant isolation (see
decision 0005), and every change here is written to the gym's audit log with
the platform person as the actor.
"""

from dataclasses import dataclass
from urllib.parse import quote

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone

from apps.accounts import services as accounts
from apps.accounts.models import User
from apps.audit import services as audit
from apps.gyms import plans as gym_plans
from apps.gyms import services as gyms
from apps.gyms.models import Gym, Role, StaffAssignment
from apps.members.models import Member, Membership
from apps.modules import services as modules
from apps.people import services as people
from apps.people.phones import InvalidPhoneNumber, normalize_phone


class PlatformProblem(Exception):
    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(reason)


def require_platform_staff(user) -> None:
    if not (user and user.is_authenticated and user.is_staff and user.is_active):
        raise PermissionDenied("Only platform staff may do this.")


@dataclass
class NewGym:
    gym: Gym
    owner: object
    owner_temporary_password: str | None


def gyms_with_counts() -> list[dict]:
    """
    Every gym with its owners and simple counts. No members' personal data.
    "active" is members with a membership valid today; "members" everyone who
    ever joined, including those who left.
    """
    member_counts = dict(
        Member.objects.values("gym_id").annotate(n=Count("id")).values_list("gym_id", "n")
    )
    today = timezone.localdate()
    active_counts = dict(
        Membership.objects.filter(
            cancelled_at__isnull=True, start_date__lte=today, end_date__gte=today
        )
        .values("gym_id")
        .annotate(n=Count("member_id", distinct=True))
        .values_list("gym_id", "n")
    )
    owners = {}
    for a in StaffAssignment.objects.filter(role=Role.OWNER, is_active=True).select_related(
        "person"
    ):
        owners.setdefault(a.gym_id, []).append(a.person.full_name)
    return [
        {
            "gym": gym,
            "members": member_counts.get(gym.id, 0),
            "active": active_counts.get(gym.id, 0),
            "owners": owners.get(gym.id, []),
            "modules": len(modules.enabled_codes(gym)),
            "standing": gym_plans.standing(gym),
        }
        for gym in Gym.objects.order_by("name")
    ]


@transaction.atomic
def register_gym(
    *, user, gym_name: str, owner_name: str, owner_phone: str, members: str = ""
) -> NewGym:
    """
    Register a gym with its main branch and its owner, and start its free
    month. How many members the gym says it has picks the plan it moves to
    afterwards (decision 0061). If the owner has no login yet, one is made with
    a temporary password, returned to be shown once.
    """
    require_platform_staff(user)
    members = (members or "").strip().replace(",", "")
    if members and not members.isdigit():
        raise PlatformProblem("members_invalid")
    member_count = int(members) if members else None
    try:
        phone = normalize_phone(owner_phone)
    except InvalidPhoneNumber:
        raise PlatformProblem("phone_invalid") from None
    owner = people.find_person_by_phone(phone)
    if owner is None:
        try:
            owner = people.create_person(full_name=owner_name, phone=phone)
        except people.InvalidPersonDetails:
            raise PlatformProblem("owner_name_required") from None
    try:
        gym = gyms.create_gym(name=gym_name, owner=owner, actor=user.person)
    except gyms.InvalidGymDetails:
        raise PlatformProblem("gym_name_required") from None
    gym_plans.start(gym=gym, members=member_count, actor=user.person)
    modules.apply_plan(gym=gym, actor=user.person)

    password = None
    if not User.objects.filter(person=owner).exists():
        password = accounts.generate_temporary_password()
        accounts.create_user_account(
            person=owner, password=password, actor=user.person, gym=gym, temporary=True
        )
    return NewGym(gym=gym, owner=owner, owner_temporary_password=password)


def set_module(*, user, gym: Gym, code: str, on: bool) -> bool:
    """Switch an application on or off for a gym, with the usual dependency rules."""
    require_platform_staff(user)
    if on:
        return modules.enable_module(gym=gym, code=code, actor=user.person)
    return modules.disable_module(gym=gym, code=code, actor=user.person)


@transaction.atomic
def set_gym_active(*, user, gym: Gym, active: bool, reason: str = "") -> Gym:
    """
    Suspend a gym (nobody can open it; nothing is deleted) or restore it.
    A reason is required to suspend.
    """
    require_platform_staff(user)
    reason = " ".join((reason or "").split())
    if not active and not reason:
        raise PlatformProblem("reason_required")
    if gym.is_active == active:
        return gym
    gym.is_active = active
    gym.save(update_fields=["is_active"])
    audit.record(
        action="gym.restored" if active else "gym.suspended",
        summary=f"{gym.name} was {'restored' if active else 'suspended'}"
        + (f": {reason[:120]}" if reason else ""),
        gym=gym,
        actor=user.person,
        target=gym,
        details={"reason": reason[:300]},
    )
    return gym


# --- The sign-in log ------------------------------------------------------------

SIGN_IN_ROWS_PER_PAGE = 50


def sign_in_log(*, user, kind="", search="", gym=None, since=None, until=None):
    """
    The sign-in log, newest first, narrowed by what the administrator chose.

    `search` matches a name or part of a username or email. `gym` narrows to people
    who work at that gym. `since` and `until` are dates (inclusive).
    """
    from apps.accounts.models import SignInEvent

    require_platform_staff(user)
    events = SignInEvent.objects.all()
    if kind:
        events = events.filter(kind=kind)
    search = (search or "").strip()
    if search:
        events = events.filter(Q(name__icontains=search) | Q(identifier__icontains=search))
    if gym is not None:
        events = events.filter(user__person__staff_assignments__gym=gym).distinct()
    if since:
        events = events.filter(created_at__date__gte=since)
    if until:
        events = events.filter(created_at__date__lte=until)
    return events


def locked_now(*, user) -> list[dict]:
    """Names locked at this moment, with the account's person if there is one."""
    from django.utils import timezone

    from apps.accounts.models import LoginThrottle
    from apps.frontdesk.services import PAIRING_KEY

    require_platform_staff(user)
    rows = []
    for lock in LoginThrottle.objects.filter(locked_until__gt=timezone.now()).order_by(
        "locked_until"
    ):
        account = (
            User.objects.filter(Q(username=lock.key) | Q(email=lock.key))
            .select_related("person")
            .first()
        )
        pairing = lock.key == PAIRING_KEY
        rows.append(
            {
                "key": lock.key,
                "label": "Connecting entrance tablets" if pairing else lock.key,
                "name": account.person.full_name if account else "",
                "pairing": pairing,
                "until": lock.locked_until,
                "minutes": max(1, round((lock.locked_until - timezone.now()).total_seconds() / 60)),
            }
        )
    return rows


# --- Everyone who signs in: usernames, emails and password resets -------------------

ACCOUNTS_PER_PAGE = 50


# What the accounts list can be narrowed to, besides a search.
ACCOUNT_KINDS = [
    ("platform", "Platform administrators"),
    ("owner", "Owners"),
    ("branch_manager", "Branch managers"),
    ("receptionist", "Receptionists"),
    ("trainer", "Trainers"),
    ("officer", "Company officers"),
]


def list_accounts(*, user, search: str = "", kind: str = "", gym=None):
    """
    Every account (platform administrators, gym staff, company officers), by
    name. Narrowed by a search, by what the person does, and by gym.
    """
    from apps.corporate.models import CompanyOfficer

    require_platform_staff(user)
    accounts_ = User.objects.select_related("person").order_by("person__full_name", "id")
    search = (search or "").strip()
    if search:
        accounts_ = accounts_.filter(
            Q(person__full_name__icontains=search)
            | Q(username__icontains=search)
            | Q(email__icontains=search)
        )
    if kind == "platform":
        accounts_ = accounts_.filter(is_staff=True)
    elif kind == "officer":
        accounts_ = accounts_.filter(
            person_id__in=CompanyOfficer.objects.filter(is_active=True).values("person_id")
        )
    elif kind in Role.values:
        staff = StaffAssignment.objects.filter(role=kind, is_active=True)
        if gym is not None:
            staff = staff.filter(gym=gym)
        accounts_ = accounts_.filter(person_id__in=staff.values("person_id"))
    if gym is not None and kind not in Role.values:
        accounts_ = accounts_.filter(
            person_id__in=StaffAssignment.objects.filter(gym=gym, is_active=True).values(
                "person_id"
            )
        )
    return accounts_


def describe_device(text: str) -> str:
    """'Chrome on Windows' from a browser's long self-description, for people."""
    text = text or ""
    if not text:
        return ""
    browser = next(
        (
            name
            for key, name in (
                ("Edg/", "Edge"),
                ("OPR/", "Opera"),
                ("Firefox/", "Firefox"),
                ("CriOS", "Chrome"),
                ("Chrome/", "Chrome"),
                ("Safari/", "Safari"),
            )
            if key in text
        ),
        "",
    )
    system = next(
        (
            name
            for key, name in (
                ("iPhone", "iPhone"),
                ("iPad", "iPad"),
                ("Android", "Android"),
                ("Windows", "Windows"),
                ("Mac OS X", "Mac"),
                ("Linux", "Linux"),
            )
            if key in text
        ),
        "",
    )
    if browser and system:
        return f"{browser} on {system}"
    return browser or system or text[:40]


def where_they_work(users) -> dict:
    """For the accounts on one page: where each person works, as short readable lines."""
    from apps.corporate.models import CompanyOfficer

    people_ids = [u.person_id for u in users]
    places = {u.id: [] for u in users}
    by_person = {u.person_id: u.id for u in users}
    for a in StaffAssignment.objects.filter(
        person_id__in=people_ids, is_active=True
    ).select_related("gym"):
        places[by_person[a.person_id]].append(f"{a.get_role_display()}, {a.gym.name}")
    for o in CompanyOfficer.objects.filter(person_id__in=people_ids, is_active=True).select_related(
        "company"
    ):
        places[by_person[o.person_id]].append(f"Logistics officer, {o.company.name}")
    for u in users:
        if u.is_staff:
            places[u.id].insert(0, "Platform administrator")
    return places


@transaction.atomic
def reset_password(*, by, account) -> str:
    """
    The platform administrator gives someone a temporary password, shown once.
    It also removes any sign-in lock. Not for your own account.
    """
    require_platform_staff(by)
    if account.pk == by.pk:
        raise PlatformProblem("reset_self")
    return accounts.set_temporary_password(user=account, actor=by.person, gym=None)


# --- Plans (decision 0061) ---------------------------------------------------------


def set_plan(*, user, gym: Gym, plan: str):
    require_platform_staff(user)
    try:
        sub = gym_plans.change_plan(gym=gym, plan=plan, actor=user.person)
    except gym_plans.PlanProblem as problem:
        raise PlatformProblem(str(problem)) from None
    modules.apply_plan(gym=gym, actor=user.person)
    return sub


def start_trial(*, user, gym: Gym):
    require_platform_staff(user)
    try:
        gym_plans.start(gym=gym, members=None, actor=user.person)
    except gym_plans.PlanProblem as problem:
        raise PlatformProblem(str(problem)) from None
    modules.apply_plan(gym=gym, actor=user.person)


def record_plan_payment(*, user, gym: Gym, months: str, method: str, reference: str, amount: str):
    require_platform_staff(user)
    try:
        months_n = int(months)
        amount_n = int(amount.replace(",", "").strip()) if (amount or "").strip() else None
    except ValueError:
        raise PlatformProblem("Write the months and the amount as numbers.") from None
    try:
        payment = gym_plans.record_payment(
            gym=gym,
            months=months_n,
            method=method,
            reference=reference,
            amount=amount_n,
            actor=user.person,
        )
    except gym_plans.PlanProblem as problem:
        raise PlatformProblem(str(problem)) from None
    modules.apply_plan(gym=gym, actor=user.person)
    return payment


def reverse_plan_payment(*, user, gym: Gym, payment_id, reason: str):
    require_platform_staff(user)
    payment = gym_plans.payments(gym).filter(public_id=payment_id).first()
    if payment is None:
        raise PlatformProblem("That payment is not this gym's.")
    try:
        return gym_plans.reverse_payment(payment=payment, reason=reason, actor=user.person)
    except gym_plans.PlanProblem as problem:
        raise PlatformProblem(str(problem)) from None


def plan_reminders(today=None) -> list[dict]:
    """
    Gyms whose time ends in 7, 3 or 1 days (or today), with a WhatsApp message
    ready for each owner. Staff press send; nothing is sent by itself.
    """
    today = today or timezone.localdate()
    rows = []
    owners = {}
    for a in StaffAssignment.objects.filter(role=Role.OWNER, is_active=True).select_related(
        "person"
    ):
        owners.setdefault(a.gym_id, a.person)
    for gym in Gym.objects.filter(is_active=True).order_by("name"):
        s = gym_plans.standing(gym, today)
        if s.days_left is None or s.days_left not in (*gym_plans.REMIND_DAYS, 0):
            continue
        owner = owners.get(gym.id)
        when = (
            "today"
            if s.days_left == 0
            else ("tomorrow" if s.days_left == 1 else f"in {s.days_left} days")
        )
        text = (
            f"Hello{(' ' + owner.full_name.split()[0]) if owner else ''}! "
            f"Your Gym OS plan for {gym.name} ends {when}. "
            f"Renew to keep everything open: {s.plan.monthly_price:,} RWF a month, "
            f"or {s.plan.yearly_price:,} RWF for a year (two months free)."
        )
        digits = "".join(ch for ch in (owner.phone if owner else "") if ch.isdigit())
        rows.append(
            {
                "gym": gym,
                "standing": s,
                "owner": owner,
                "whatsapp": f"https://wa.me/{digits}?text={quote(text)}" if digits else "",
            }
        )
    return rows
