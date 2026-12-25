"""
Putting the owner's figures together.

Each number is worked out by the module that owns the data (members, billing,
attendance). This file only decides which figures to show and for which dates.
Figures for an application the gym has not switched on are left out (None).
"""

from dataclasses import dataclass, field
from datetime import date, timedelta
from urllib.parse import quote

from django.db.models import Count, Sum
from django.utils import timezone

from apps.attendance import services as attendance
from apps.billing import services as billing
from apps.corporate import services as corporate
from apps.gyms import plans as gym_plans
from apps.gyms.models import Branch, Gym
from apps.members import services as members
from apps.members.models import JoinedBecause
from apps.modules import services as modules
from apps.modules.catalog import ATTENDANCE_ACCESS, CORPORATE_WELLNESS, PAYMENTS_FINANCE

SOON_DAYS = 7
LATER_DAYS = 30
LAPSED_DAYS = 30
NOT_VISITING_DAYS = 14


def month_start(day: date) -> date:
    return day.replace(day=1)


def previous_month(day: date) -> tuple[date, date]:
    """The first and last day of the month before `day`'s month."""
    last = month_start(day) - timedelta(days=1)
    return month_start(last), last


def with_shares(rows: list[dict]) -> list[dict]:
    """Add `share` (0 to 100) to each row, relative to the largest, for drawing bars."""
    largest = max((row["amount"] for row in rows), default=0)
    for row in rows:
        row["share"] = round(row["amount"] * 100 / largest) if largest else 0
    return rows


@dataclass
class MoneyFigures:
    collected_today: int
    collected_this_month: int
    collected_last_month: int
    owed_by_members: int
    by_method: list[dict]
    by_package: list[dict]


@dataclass
class VisitFigures:
    today: int
    this_month: int
    not_visiting: int


@dataclass
class Overview:
    today: date
    month_start: date
    active_members: int
    new_members_this_month: int
    ending_soon: int
    lapsed: int
    ending_soon_list: list = field(default_factory=list)
    ending_soon_value: int = 0
    money: MoneyFigures | None = None
    visits: VisitFigures | None = None
    clients_today: int = 0
    clients_this_month: int = 0
    tablet_today: int = 0
    today_cash: int = 0
    today_mobile: int = 0
    per_day: list = field(default_factory=list)
    companies: list = field(default_factory=list)
    companies_total: int = 0
    cash_by_person: list = field(default_factory=list)
    active_by_package: list = field(default_factory=list)
    cancelled_today: list = field(default_factory=list)
    insights: list = field(default_factory=list)

    @property
    def package_total(self) -> int:
        return sum(people for _name, people in self.active_by_package)

    @property
    def package_mix(self) -> list:
        """Each package with its colour and share of the active members, for the ring."""
        total = self.package_total
        rows = []
        for index, (name, people) in enumerate(self.active_by_package):
            rows.append(
                {
                    "name": name,
                    "people": people,
                    "share": round(100 * people / total) if total else 0,
                    "colour": RING_COLOURS[index % len(RING_COLOURS)],
                }
            )
        return rows

    @property
    def package_ring(self) -> str:
        """The CSS for the ring: one slice per package, in proportion to its members."""
        total = self.package_total
        if not total:
            return "var(--sunken)"
        parts, start = [], 0.0
        for row in self.package_mix:
            end = start + 360 * row["people"] / total
            parts.append(f"{row['colour']} {start:.1f}deg {end:.1f}deg")
            start = end
        return "conic-gradient(" + ", ".join(parts) + ")"


# Blues first, so the ring matches the rest of the page; more packages get other calm colours.
RING_COLOURS = ["#1757f0", "#6b95f6", "#b9cdfb", "#0f6a3d", "#d99a2b", "#5f43a1", "#9298a4"]


def overview(gym: Gym, today: date) -> Overview:
    start = month_start(today)
    soon = members.ending_soon(gym, today, SOON_DAYS)
    result = Overview(
        today=today,
        month_start=start,
        active_members=members.members_with_valid_membership(gym, today).count(),
        new_members_this_month=members.new_member_count(gym, start, today),
        ending_soon=soon.count(),
        lapsed=members.lapsed(gym, today, LAPSED_DAYS).count(),
        ending_soon_list=list(soon[:8]),
        ending_soon_value=sum(m.price_rwf for m in soon),
        active_by_package=members.active_by_package(gym, today),
        cancelled_today=list(members.cancelled_on(gym, today)),
    )

    if modules.is_enabled(gym, PAYMENTS_FINANCE):
        last_start, last_end = previous_month(today)
        result.money = MoneyFigures(
            collected_today=billing.collected_between(gym, today, today),
            collected_this_month=billing.collected_between(gym, start, today),
            collected_last_month=billing.collected_between(gym, last_start, last_end),
            owed_by_members=billing.total_outstanding(gym),
            by_method=with_shares(billing.collected_by_method(gym, start, today)),
            by_package=with_shares(billing.sales_by_package(gym, start, today)),
        )

    if modules.is_enabled(gym, ATTENDANCE_ACCESS):
        result.visits = VisitFigures(
            today=attendance.check_in_count(gym, today, today),
            this_month=attendance.check_in_count(gym, start, today),
            not_visiting=attendance.not_visiting(gym, today, NOT_VISITING_DAYS).count(),
        )
        result.clients_today = result.visits.today
        result.clients_this_month = (
            attendance.check_ins_between(gym, start, today).values("member_id").distinct().count()
        )
        result.tablet_today = attendance.check_ins_on(gym, today).filter(method="tablet").count()

    if result.money is not None:
        split = billing.collected_today_by_kind(gym, today)
        result.today_cash, result.today_mobile = split["cash"], split["mobile"] + split["other"]
        result.per_day = billing.collected_per_day(gym, start, today)
        result.cash_by_person = billing.cash_by_person_today(gym)

    if modules.is_enabled(gym, CORPORATE_WELLNESS):
        result.companies = corporate.gym_company_month(gym, today)
        result.companies_total = sum(r["amount_rwf"] for r in result.companies)
        company_people = corporate.visits_for_gym(gym, start, today)
        result.clients_this_month += company_people.values("employee_id").distinct().count()
        today_company = corporate.visits_for_gym(gym, today, today)
        result.clients_today += today_company.count()
        result.tablet_today += today_company.filter(method="tablet").count()

    result.insights = insights(gym, today, result)
    return result


def insights(gym: Gym, today: date, figures: "Overview") -> list[dict]:
    """
    A few plain sentences from the gym's own data, each with a link to act on.
    Only shown when the data supports them.
    """
    found = []
    if figures.ending_soon:
        found.append(
            {
                "icon": "refresh",
                "title": f"{figures.ending_soon} memberships end within {SOON_DAYS} days",
                "text": f"{figures.ending_soon_value:,} RWF at stake. Call them before they lapse.",
                "link": "dashboard:renewals",
                "link_text": "See who",
            }
        )
    if modules.is_enabled(gym, ATTENDANCE_ACCESS):
        hours = attendance.busiest_hours(gym, today - timedelta(days=28))
        if sum(n for _, n in hours) >= 20:
            by_hour = dict(hours)
            start_hour = max(by_hour, key=lambda h: by_hour[h] + by_hour.get(h + 1, 0))
            midday = sum(by_hour.get(h, 0) for h in range(9, 16))
            peak = by_hour[start_hour] + by_hour.get(start_hour + 1, 0)
            quiet_text = (
                "Mid-day (09:00–16:00) is quiet: a daytime offer could fill it."
                if midday < peak
                else "Visits are spread through the day."
            )
            found.append(
                {
                    "icon": "clock",
                    "title": f"Busiest: {start_hour:02d}:00–{start_hour + 2:02d}:00",
                    "text": f"From the last 4 weeks of check-ins. {quiet_text}",
                    "link": "",
                    "link_text": "",
                }
            )
        at_risk = attendance.streak_at_risk(gym, today)
        if at_risk:
            found.append(
                {
                    "icon": "spark",
                    "title": f"{len(at_risk)} members may lose their streak",
                    "text": "They came twice last week but not yet this week. "
                    "A friendly message helps.",
                    "link": "",
                    "link_text": "",
                    "people": [m.full_name for m in at_risk[:6]],
                }
            )
    for row in figures.companies:
        state = row["last_bill"]
        if state is not None and state.overdue:
            days = (today - state.bill.due_on).days
            found.append(
                {
                    "icon": "building",
                    "title": f"{row['company'].name}'s bill is {days} days late",
                    "text": f"{state.owed_rwf:,} RWF for {state.bill.period_start:%B}. "
                    "Remind their logistics officer.",
                    "link": "corporate:bill_list",
                    "link_text": "Open bills",
                }
            )
    return found[:5]


class RenewalView:
    SOON = "soon"
    LATER = "later"
    LAPSED = "lapsed"


def renewals(gym: Gym, today: date, view: str) -> list:
    """
    The memberships for one tab of the Renewals page, each with `owes_rwf`
    added when the gym uses Payments and Finance.
    """
    if view == RenewalView.LAPSED:
        memberships = members.lapsed(gym, today, LAPSED_DAYS)
    else:
        days = LATER_DAYS if view == RenewalView.LATER else SOON_DAYS
        memberships = members.ending_soon(gym, today, days)
    memberships = list(memberships[:200])

    balances = {}
    if modules.is_enabled(gym, PAYMENTS_FINANCE):
        balances = billing.balances_for(gym, {m.member_id for m in memberships})
    for membership in memberships:
        membership.owes_rwf = balances.get(membership.member_id, 0)
        membership.days_from_today = (membership.end_date - today).days
        _add_message(gym, membership, lapsed=view == RenewalView.LAPSED)
    return memberships


def _add_message(gym: Gym, membership, *, lapsed: bool) -> None:
    """The WhatsApp and SMS links, with the words written; the gym's own phone sends."""
    first = membership.member.full_name.split()[0]
    day = f"{membership.end_date.day} {membership.end_date:%b}"
    if lapsed:
        text = (
            f"Hello {first}, we miss you at {gym.name}. Your {membership.package_name} "
            f"ended on {day}. Come back any time: renew at the desk or reply here."
        )
    else:
        text = (
            f"Hello {first}, your {membership.package_name} at {gym.name} ends on {day}. "
            "Would you like to renew? Reply here or pass by the desk."
        )
    phone = membership.member.person.phone
    membership.tap_reason = "lapsed" if lapsed else "ending"
    membership.whatsapp_url = f"https://wa.me/{phone.lstrip('+')}?text={quote(text)}"
    membership.sms_url = f"sms:{phone}?body={quote(text)}"


# --- Trial passes, and whether they turn into members -------------------------

# How long after a trial ends a purchase still counts as that trial working.
CONVERSION_DAYS = 30


@dataclass
class Trial:
    """One person given a way in, and what became of it."""

    membership: object
    member: object
    days_left: int
    visits: int
    bought: object = None
    ended: bool = False

    @property
    def converted(self) -> bool:
        return self.bought is not None

    @property
    def came_back(self) -> bool:
        """More than the first visit: the signal that they might stay."""
        return self.visits > 1


def trials(gym: Gym, day: date | None = None, *, days_back: int = 60) -> list[Trial]:
    """
    Everyone on a trial pass, and everyone whose trial ended recently,
    newest first.

    A trial counts as converted when that member bought something that is
    not a trial, on or after the day the trial started. Nothing records the
    conversion: it is read off what they bought, so it cannot drift.
    """
    day = timezone.localdate() if day is None else day
    started_after = day - timedelta(days=days_back)
    on_trial = list(
        members.memberships_in(gym)
        .filter(
            package__is_trial=True,
            cancelled_at__isnull=True,
            start_date__gte=started_after,
        )
        .select_related("member", "package")
        .order_by("-start_date", "-id")[:200]
    )
    if not on_trial:
        return []

    member_ids = {m.member_id for m in on_trial}
    bought = {}
    for sale in (
        members.memberships_in(gym)
        .filter(member_id__in=member_ids, package__is_trial=False, cancelled_at__isnull=True)
        .select_related("package")
        .order_by("start_date")
    ):
        bought.setdefault(sale.member_id, sale)

    visits = attendance.visit_counts(gym, member_ids, started_after, day)

    found = []
    for membership in on_trial:
        sale = bought.get(membership.member_id)
        if sale is not None and sale.start_date < membership.start_date:
            sale = None  # they were already a member; this was not a way in
        found.append(
            Trial(
                membership=membership,
                member=membership.member,
                days_left=(membership.end_date - day).days,
                visits=visits.get(membership.member_id, 0),
                bought=sale,
                ended=membership.end_date < day,
            )
        )
    return found


def trial_figures(gym: Gym, start: date, end: date) -> dict:
    """How many trials were given out in a stretch of days, and how many bought."""
    given = (
        members.memberships_in(gym)
        .filter(package__is_trial=True, start_date__range=(start, end), cancelled_at__isnull=True)
        .count()
    )
    converted = sum(
        1
        for trial in trials(gym, end, days_back=(end - start).days + CONVERSION_DAYS)
        if trial.converted and start <= trial.membership.start_date <= end
    )
    return {
        "given": given,
        "converted": converted,
        "rate": round(converted * 100 / given) if given else 0,
    }


# --- Growth: who came, who went, and what it is worth -------------------------

# A member who has not come for this long has gone, whatever their card says.
GONE_DAYS = 30


def growth(gym: Gym, start: date, end: date) -> dict:
    """
    What happened to the size of this gym between two days.

    Joined and left are counted from different things on purpose. Joined is
    people written down. Left is memberships that ran out and were not
    renewed, because a gym loses a member when they stop paying, not when
    somebody remembers to mark them gone.
    """
    joined = list(
        members.joined_between(gym, start, end).select_related("invited_by").order_by("-joined_on")
    )
    left = list(members.lapsed_between(gym, start, end)[:200])

    sources = {}
    for member in joined:
        key = member.joined_because or ""
        sources[key] = sources.get(key, 0) + 1
    labels = dict(JoinedBecause.choices)
    where_from = sorted(
        (
            {
                "code": code,
                "label": labels.get(code, "Not recorded"),
                "count": count,
                "share": round(count * 100 / len(joined)) if joined else 0,
            }
            for code, count in sources.items()
        ),
        key=lambda row: -row["count"],
    )

    at_risk = _at_risk(gym, end)
    return {
        "start": start,
        "end": end,
        "joined": joined,
        "joined_count": len(joined),
        "left": left,
        "left_count": len(left),
        "net": len(joined) - len(left),
        "where_from": where_from,
        "recorded": sum(row["count"] for row in where_from if row["code"]),
        "trials": trial_figures(gym, start, end),
        "at_risk": at_risk,
        "at_risk_rwf": sum(m.price_rwf for m in at_risk),
        "lost_rwf": sum(m.price_rwf for m in left),
    }


def _at_risk(gym: Gym, day: date):
    """
    Members still paid up who have stopped coming.

    Nothing has gone wrong yet, which is the point: these are the ones that
    can still be saved, and each one is worth what they last paid.
    """
    running = list(
        members.running_on(gym, day).select_related("member__person").order_by("end_date")[:300]
    )
    if not running:
        return []
    last_seen = attendance.last_seen_for(gym, {m.member_id for m in running})
    quiet = []
    for membership in running:
        seen = last_seen.get(membership.member_id)
        days = (day - seen).days if seen else (day - membership.start_date).days
        if days >= GONE_DAYS:
            membership.days_quiet = days
            membership.last_seen_on = seen
            quiet.append(membership)
    quiet.sort(key=lambda m: -m.days_quiet)
    return quiet


# --- The report the desk and the owner read -----------------------------------

PREVIEW_ROWS = 10


@dataclass
class GymReport:
    """
    What happened at the gym between two days: money in, subscriptions sold,
    and who came.

    The lists are left unread (querysets) so the page can show a few rows and
    the download can write all of them without asking twice.
    """

    start: date
    end: date
    collected_rwf: int = 0
    by_method: list[dict] = field(default_factory=list)
    by_package: list[dict] = field(default_factory=list)
    sales: object = None
    sales_count: int = 0
    sales_value: int = 0
    visits: object = None
    visits_count: int = 0
    companies: list = field(default_factory=list)
    companies_total: int = 0
    company_visits: int = 0
    has_money: bool = False
    has_visits: bool = False
    has_companies: bool = False
    # A company was chosen: the report is about that company's staff.
    company: object = None
    participation: object = None


def gym_report(gym: Gym, *, start: date, end: date, name: str = "", company=None) -> GymReport:
    """
    The figures and the lists behind them for one stretch of days.

    Only the parts the gym has switched on are filled in: a gym without
    Payments and Finance has no money to report, and one without Attendance
    has no visits.
    """
    report = GymReport(start=start, end=end)

    # Choosing a company asks "how did its staff take part?". Members' money and
    # packages have nothing to do with a company, so they are left out.
    if company is not None and modules.is_enabled(gym, CORPORATE_WELLNESS):
        report.company = company
        report.has_companies = True
        report.participation = corporate.company_participation(gym, company, start, end)
        report.companies = report.participation.by_service
        report.companies_total = report.participation.amount_rwf
        report.company_visits = report.participation.visits
        return report

    if modules.is_enabled(gym, PAYMENTS_FINANCE):
        report.has_money = True
        report.collected_rwf = billing.collected_between(gym, start, end)
        report.by_method = billing.collected_by_method(gym, start, end)
        report.sales = billing.sales_between(gym, start, end, name)
        totals = report.sales.aggregate(count=Count("id"), value=Sum("amount_rwf"))
        report.sales_count = totals["count"] or 0
        report.sales_value = totals["value"] or 0
        report.by_package = _by_package(report.sales)

    if modules.is_enabled(gym, ATTENDANCE_ACCESS):
        report.has_visits = True
        report.visits = attendance.check_ins_between(gym, start, end, name).order_by(
            "-checked_in_at"
        )
        report.visits_count = report.visits.count()

    if modules.is_enabled(gym, CORPORATE_WELLNESS):
        report.has_companies = True
        visits = corporate.visits_for_gym(gym, start, end, company.id if company else None)
        report.companies = corporate.report_totals(
            corporate.report_lines(gym, start=start, end=end, company=company)
        )
        report.companies_total = sum(amount for _, _, amount in report.companies)
        report.company_visits = visits.count()

    return report


def _by_package(sales) -> list[dict]:
    """How many of each package were sold, and for how much, largest first."""
    rows = (
        sales.values("membership__package_name")
        .annotate(amount=Sum("amount_rwf"), count=Count("id"))
        .order_by("-amount")
    )
    return [
        {"label": row["membership__package_name"], "amount": row["amount"], "count": row["count"]}
        for row in rows
    ]


# --- The gym's own plan with Gym OS (decision 0061) ----------------------------


@dataclass
class PlanUsage:
    standing: object
    active_members: int
    branches: int
    over_limit: bool
    next_plan: object


def plan_usage(gym: Gym, today: date | None = None) -> PlanUsage:
    """Where the gym stands, and whether it has outgrown its plan. Nobody is ever refused."""
    today = today or timezone.localdate()
    s = gym_plans.standing(gym, today)
    active = members.members_with_valid_membership(gym, today).count()
    branches = Branch.objects.for_gym(gym).filter(is_active=True).count()
    over = bool(s.plan and s.plan.member_limit is not None and active > s.plan.member_limit)
    upgrade = gym_plans.next_plan(s.plan.code) if s.plan else None
    return PlanUsage(s, active, branches, over, upgrade)


def plan_reference(gym: Gym) -> str:
    """What the gym writes on a payment to Gym OS, so it is matched to them."""
    return "GYM-" + gym.public_id.hex[:6].upper()


def whatsapp_to_gym_os(number: str, text: str) -> str:
    """A link that opens WhatsApp to Gym OS with the message written. Empty without a number."""
    digits = "".join(ch for ch in number or "" if ch.isdigit())
    return f"https://wa.me/{digits}?text={quote(text)}" if digits else ""
