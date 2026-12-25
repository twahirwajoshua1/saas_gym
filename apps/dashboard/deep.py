"""
The deep figures: Premium's advanced dashboard. Decision 0070.

Six questions an owner asks, each answered from records the gym already keeps
(nothing estimated):

1. How much came in each month (memberships and shop), and from how many people.
2. How many members stayed, joined and left each month.
3. When the gym is busy (check-ins by day and hour).
4. Which classes fill and which stand empty, and which coach fills the room.
5. What sells (packages by value).
6. How often members actually come.
"""

from dataclasses import dataclass, field
from datetime import date, timedelta

from django.db.models import Count, Q, Sum
from django.db.models.functions import ExtractHour, ExtractIsoWeekDay
from django.utils import timezone

from apps.attendance.models import CheckIn
from apps.billing import services as billing
from apps.billing.models import Payment
from apps.classes.models import ClassSession
from apps.gyms.models import Gym
from apps.members import services as members
from apps.shop.models import Sale

MONTHS = 6
BUSY_WEEKS = 8
FIRST_HOUR, LAST_HOUR = 5, 22


def _month_starts(today: date, count: int) -> list[date]:
    months = [today.replace(day=1)]
    while len(months) < count:
        months.append((months[-1] - timedelta(days=1)).replace(day=1))
    return list(reversed(months))


def _month_end(start: date) -> date:
    return (start.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)


def _shares(rows: list[dict], key: str = "amount") -> list[dict]:
    top = max((r[key] for r in rows), default=0) or 1
    for row in rows:
        row["share"] = round(100 * row[key] / top)
    return rows


@dataclass
class Deep:
    money: list[dict] = field(default_factory=list)
    people: list[dict] = field(default_factory=list)
    busy: list[dict] = field(default_factory=list)
    hours: list[int] = field(default_factory=list)
    classes: list[dict] = field(default_factory=list)
    coaches: list[dict] = field(default_factory=list)
    packages: list[dict] = field(default_factory=list)
    visits_per_member: float = 0.0
    revenue_per_member: int = 0
    retention_percent: int = 0


def money_by_month(gym: Gym, months: list[date]) -> list[dict]:
    rows = []
    for start in months:
        end = _month_end(start)
        paid = (
            Payment.objects.for_gym(gym)
            .filter(received_on__range=(start, end), reversal__isnull=True)
            .aggregate(n=Sum("amount_rwf"), people=Count("member", distinct=True))
        )
        shop = (
            Sale.objects.for_gym(gym)
            .filter(sold_at__date__range=(start, end), reversal__isnull=True)
            .aggregate(n=Sum("total_rwf"))
        )
        rows.append(
            {
                "label": start.strftime("%b %Y"),
                "amount": (paid["n"] or 0) + (shop["n"] or 0),
                "shop": shop["n"] or 0,
                "payers": paid["people"] or 0,
            }
        )
    return _shares(rows)


def people_by_month(gym: Gym, months: list[date], today: date) -> list[dict]:
    rows = []
    for start in months:
        end = min(_month_end(start), today)
        active = members.members_with_valid_membership(gym, end).count()
        joined = members.memberships_in(gym).filter(start_date__range=(start, end)).count()
        lost = members.lapsed_between(gym, start, end).count()
        rows.append(
            {"label": start.strftime("%b"), "amount": active, "joined": joined, "lost": lost}
        )
    return _shares(rows)


def busy_hours(gym: Gym, today: date) -> tuple[list[dict], list[int]]:
    since = today - timedelta(weeks=BUSY_WEEKS)
    counts = {
        (r["day"], r["hour"]): r["n"]
        for r in CheckIn.objects.for_gym(gym)
        .filter(checked_in_on__gte=since)
        .annotate(
            day=ExtractIsoWeekDay("checked_in_at"),
            hour=ExtractHour("checked_in_at", tzinfo=timezone.get_current_timezone()),
        )
        .values("day", "hour")
        .annotate(n=Count("id"))
    }
    top = max(counts.values(), default=0) or 1
    hours = list(range(FIRST_HOUR, LAST_HOUR + 1))
    names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    days = []
    for number, name in enumerate(names, start=1):
        cells = []
        for hour in hours:
            n = counts.get((number, hour), 0)
            # Five shades, so a glance shows the busy hours.
            cells.append({"hour": hour, "n": n, "level": 0 if n == 0 else 1 + int(4 * n / top)})
        days.append({"name": name, "cells": cells})
    return days, hours


def class_fill(gym: Gym, today: date) -> tuple[list[dict], list[dict]]:
    since = today - timedelta(weeks=BUSY_WEEKS)
    sessions = ClassSession.objects.for_gym(gym).filter(
        held_on__range=(since, today - timedelta(days=1)), cancelled_at__isnull=True
    )

    def rows_by(field_name: str, label):
        # Places are summed on their own: joined with the bookings, each class
        # would count its places once per booking.
        places = {
            r[field_name]: (r["places"] or 0, r["held"])
            for r in sessions.values(field_name).annotate(places=Sum("places"), held=Count("id"))
        }
        taken = {
            r[field_name]: r
            for r in sessions.values(field_name).annotate(
                booked=Count("bookings", filter=Q(bookings__cancelled_at__isnull=True)),
                came=Count("bookings", filter=Q(bookings__came_at__isnull=False)),
            )
        }
        rows = []
        for key, (room, held) in places.items():
            if not key or not room:
                continue
            got = taken.get(key, {"booked": 0, "came": 0})
            rows.append(
                {
                    "label": key,
                    "amount": round(100 * got["booked"] / room),
                    "held": held,
                    "came": got["came"],
                    "booked": got["booked"],
                }
            )
        rows.sort(key=lambda row: -row["amount"])
        for row in rows:
            row["share"] = min(100, row["amount"])
        return rows

    by_class = rows_by("class_type__name", lambda r: r["class_type__name"])
    by_coach = rows_by(
        "trainer__staff__person__full_name", lambda r: r["trainer__staff__person__full_name"]
    )
    return by_class, by_coach


def _from_first_record(rows: list[dict]) -> list[dict]:
    """Leave out the months before the gym's first record: they are not "zero", just not here."""
    while len(rows) > 1 and not rows[0]["amount"]:
        rows = rows[1:]
    return rows


def figures(gym: Gym, today: date | None = None) -> Deep:
    today = today or timezone.localdate()
    months = _month_starts(today, MONTHS)
    deep = Deep()
    deep.money = _from_first_record(money_by_month(gym, months))
    deep.people = _from_first_record(people_by_month(gym, months, today))
    deep.busy, deep.hours = busy_hours(gym, today)
    deep.classes, deep.coaches = class_fill(gym, today)
    deep.packages = _shares(billing.sales_by_package(gym, today - timedelta(days=90), today)[:8])
    active = members.members_with_valid_membership(gym, today)
    active_count = active.count()
    visits = (
        CheckIn.objects.for_gym(gym)
        .filter(checked_in_on__gt=today - timedelta(days=30), member__in=active)
        .count()
    )
    deep.visits_per_member = round(visits / active_count, 1) if active_count else 0.0
    this_month = deep.money[-1]["amount"] if deep.money else 0
    deep.revenue_per_member = round(this_month / active_count) if active_count else 0
    if len(deep.people) >= 2 and deep.people[-2]["amount"]:
        previous = deep.people[-2]["amount"]
        deep.retention_percent = max(
            0, round(100 * (previous - deep.people[-1]["lost"]) / previous)
        )
    return deep
