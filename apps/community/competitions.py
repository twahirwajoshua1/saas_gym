"""
Streaks, leaderboards and crew figures built on gym data.

The community keeps only "this profile visited this gym on this day" (WeekTally).
Weights and class attendance are read from the gym's own tables, one gym at a
time, in that gym's own tenant. Nothing from one gym is shown to another gym's
people: a board is always "people linked to THIS gym". Boards show usernames only,
weights only as percentages (never kilograms), and leave out anybody who has
switched on "Hide my activity" (who then cannot see anyone else's either).
"""

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Count
from django.utils import timezone

from apps.classes.models import Booking
from apps.community.models import (
    GymLink,
    MeetupJoin,
    PostKind,
    Profile,
    ProfileKind,
    WeekTally,
)
from apps.core import tenant_db
from apps.gyms.models import Gym
from apps.members.models import Member
from apps.training.models import BodyGoal, WeightLog

# --- Placeholders (open question 31) ----------------------------------------------
# The real targets, bonuses and promotions are not decided. These only make the
# mechanism work; there are no rewards.
STREAK_WEEKLY_TARGET = 2  # visits in a week for the week to count
STREAK_BADGES = (4, 12, 52)  # weeks in a row
BOARD_SIZE = 5
PERIODS = ("week", "month")


def week_start(day: date) -> date:
    return day - timedelta(days=day.weekday())


def month_start(day: date) -> date:
    return day.replace(day=1)


def period_start(period: str, today: date | None = None) -> date:
    today = today or timezone.localdate()
    return week_start(today) if period == "week" else month_start(today)


# --- Hide my activity ---


def set_hide_activity(profile: Profile, hidden: bool) -> None:
    profile.hide_activity = bool(hidden)
    profile.save(update_fields=["hide_activity"])


def can_see_others(viewer: Profile) -> bool:
    """Like WhatsApp's last seen: if you hide yours you cannot see anyone else's."""
    return not viewer.hide_activity


# --- Visits and streaks ---


def visit_days(profile_ids, start: date, end: date | None = None) -> dict:
    """{profile id: different days visited from start to end; a day at two gyms counts once}."""
    rows = WeekTally.objects.filter(profile_id__in=list(profile_ids), day__gte=start)
    if end is not None:
        rows = rows.filter(day__lte=end)
    days = defaultdict(set)
    for pid, day in rows.values_list("profile_id", "day"):
        days[pid].add(day)
    return {pid: len(found) for pid, found in days.items()}


def streak(profile: Profile, today: date | None = None) -> int:
    """
    Weeks in a row with at least STREAK_WEEKLY_TARGET visits. A week still in progress
    never breaks it (rest days are fine); a finished week below the target does.
    """
    today = today or timezone.localdate()
    this_week = week_start(today)
    first = this_week - timedelta(weeks=60)
    per_week = defaultdict(set)
    for (day,) in WeekTally.objects.filter(profile=profile, day__gte=first).values_list("day"):
        per_week[week_start(day)].add(day)
    count = 0
    week = this_week
    if len(per_week[week]) >= STREAK_WEEKLY_TARGET:
        count += 1
    week -= timedelta(weeks=1)
    while len(per_week[week]) >= STREAK_WEEKLY_TARGET:
        count += 1
        week -= timedelta(weeks=1)
        if week < first:
            break
    return count


def badges_for(weeks: int) -> list[int]:
    """The badge levels a streak has reached."""
    return [level for level in STREAK_BADGES if weeks >= level]


# --- Who is on a gym's boards ---


def gym_profiles(gym: Gym):
    """Member profiles linked to this gym (never the other gyms' people)."""
    return Profile.objects.filter(
        kind=ProfileKind.MEMBER,
        removed_at__isnull=True,
        username__isnull=False,
        gym_links__gym=gym,
    ).distinct()


def _visible(profiles):
    return [p for p in profiles if not p.hide_activity]


def _members_of(gym: Gym, profiles) -> dict:
    """{profile id: Member} for these profiles in this gym, read in the gym's own tenant."""
    tenant_db.set_current_gym(gym.pk)
    by_person = {p.person_id: p for p in profiles}
    members = Member.objects.for_gym(gym).filter(person_id__in=list(by_person))
    return {by_person[m.person_id].pk: m for m in members}


# --- Attendance ---


def attendance_board(viewer: Profile, gym: Gym, period: str) -> dict:
    """Top visits at this gym this week or month, plus the viewer's own place (private)."""
    if period not in PERIODS:
        period = "week"
    start = period_start(period)
    everyone = list(gym_profiles(gym))
    shown = _visible(everyone)
    people = {p.pk: p for p in shown}
    if not viewer.hide_activity and viewer.pk not in people and viewer in everyone:
        people[viewer.pk] = viewer
    counts = defaultdict(int)
    for pid, _day in (
        WeekTally.objects.filter(gym=gym, day__gte=start, profile_id__in=list(people))
        .values_list("profile_id", "day")
        .distinct()
    ):
        counts[pid] += 1
    ranked = sorted(counts.items(), key=lambda item: (-item[1], people[item[0]].username))
    mine = _own_place(viewer, gym, start, everyone)
    rows = []
    if can_see_others(viewer):
        rows = [
            {"username": people[pid].username, "count": number}
            for pid, number in ranked[:BOARD_SIZE]
        ]
    return {"period": period, "rows": rows, "mine": mine, "visible": can_see_others(viewer)}


def _own_place(viewer: Profile, gym: Gym, start: date, everyone) -> dict | None:
    """ "You are #14 of 120": private to the viewer, hidden or not."""
    if viewer not in everyone:
        return None
    pool = {p.pk for p in everyone if not p.hide_activity} | {viewer.pk}
    counts = defaultdict(int)
    for pid, _day in (
        WeekTally.objects.filter(gym=gym, day__gte=start, profile_id__in=list(pool))
        .values_list("profile_id", "day")
        .distinct()
    ):
        counts[pid] += 1
    mine = counts.get(viewer.pk, 0)
    better = sum(1 for pid, number in counts.items() if pid != viewer.pk and number > mine)
    return {"rank": better + 1, "of": len(pool), "visits": mine}


# --- Weight (percentages only, never kilograms) ---


def weight_changes(gym: Gym, profiles) -> dict:
    """
    {profile id: {"pct": percent change this month, "goal": percent of the way to the goal}}
    for people with at least two weigh-ins that show a change.
    """
    today = timezone.localdate()
    start = month_start(today)
    members = _members_of(gym, profiles)
    if not members:
        return {}
    ids = {m.pk: pid for pid, m in members.items()}
    logs = defaultdict(list)
    for log in WeightLog.objects.for_gym(gym).filter(
        member_id__in=list(ids), measured_on__lte=today
    ):
        logs[log.member_id].append(log)
    goals = {
        g.member_id: g.target_kg
        for g in BodyGoal.objects.for_gym(gym).filter(member_id__in=list(ids))
    }
    found = {}
    for member_id, entries in logs.items():
        entries.sort(key=lambda e: (e.measured_on, e.id))
        this_month = [e for e in entries if e.measured_on >= start]
        if not this_month:
            continue
        before = [e for e in entries if e.measured_on < start]
        base = before[-1].kg if before else this_month[0].kg
        current = this_month[-1].kg
        if (not before and len(this_month) < 2) or base == current or base <= 0:
            continue
        pct = ((current - base) / base * Decimal(100)).quantize(Decimal("0.1"))
        goal = None
        target = goals.get(member_id)
        if target is not None and base != target:
            reached = (base - current) / (base - target) * Decimal(100)
            goal = int(max(Decimal(0), min(Decimal(100), reached)))
        found[ids[member_id]] = {"pct": pct, "goal": goal}
    return found


def weight_boards(viewer: Profile, gym: Gym) -> dict:
    """Top 5 weight loss and top 5 weight gain this month, by percentage change."""
    if not can_see_others(viewer):
        return {"visible": False, "loss": [], "gain": []}
    people = {p.pk: p for p in _visible(gym_profiles(gym))}
    changes = weight_changes(gym, people.values())
    rows = [
        {"username": people[pid].username, "pct": data["pct"], "goal": data["goal"]}
        for pid, data in changes.items()
    ]
    loss = sorted((r for r in rows if r["pct"] < 0), key=lambda r: (r["pct"], r["username"]))
    gain = sorted((r for r in rows if r["pct"] > 0), key=lambda r: (-r["pct"], r["username"]))
    return {"visible": True, "loss": loss[:BOARD_SIZE], "gain": gain[:BOARD_SIZE]}


# --- Classes ---


def class_boards(viewer: Profile, gym: Gym, period: str) -> dict:
    """One board per class type: who came to the most classes of that type."""
    if not can_see_others(viewer):
        return {"visible": False, "boards": []}
    if period not in PERIODS:
        period = "week"
    start = period_start(period)
    people = {p.pk: p for p in _visible(gym_profiles(gym))}
    members = _members_of(gym, people.values())
    by_member = {m.pk: pid for pid, m in members.items()}
    rows = (
        Booking.objects.for_gym(gym)
        .filter(
            member_id__in=list(by_member),
            came_at__isnull=False,
            cancelled_at__isnull=True,
            session__held_on__gte=start,
            session__cancelled_at__isnull=True,
        )
        .values("session__class_type__name", "member_id")
        .annotate(n=Count("id"))
    )
    grouped = defaultdict(list)
    for row in rows:
        grouped[row["session__class_type__name"]].append(
            {"username": people[by_member[row["member_id"]]].username, "count": row["n"]}
        )
    boards = []
    for name in sorted(grouped):
        top = sorted(grouped[name], key=lambda r: (-r["count"], r["username"]))[:BOARD_SIZE]
        boards.append({"class_name": name, "rows": top})
    return {"visible": True, "boards": boards}


# --- Crew ---


def _crew_profiles(viewer: Profile):
    from apps.community import services as community

    return list(Profile.objects.filter(pk__in=community.crew_ids(viewer), removed_at__isnull=True))


def crew_activity(viewer: Profile, gym: Gym | None) -> dict:
    """Each crew member's visits this week and month, streak and weight progress."""
    if not can_see_others(viewer):
        return {"visible": False, "rows": []}
    crew = [p for p in _crew_profiles(viewer) if not p.hide_activity]
    today = timezone.localdate()
    weeks = visit_days([p.pk for p in crew], week_start(today))
    months = visit_days([p.pk for p in crew], month_start(today))
    weight = {}
    if gym is not None:
        here = [p for p in crew if GymLink.objects.filter(profile=p, gym=gym).exists()]
        weight = weight_changes(gym, here)
    rows = []
    for p in sorted(crew, key=lambda p: p.username):
        weeks_in_row = streak(p, today)
        rows.append(
            {
                "username": p.username,
                "week": weeks.get(p.pk, 0),
                "month": months.get(p.pk, 0),
                "streak": weeks_in_row,
                "badges": badges_for(weeks_in_row),
                "weight": weight.get(p.pk),
            }
        )
    return {"visible": True, "rows": rows}


def crew_vs_crew(viewer: Profile) -> dict:
    """
    My crew's visits this month against the crew of each of my crew members. A crew is a
    person and everybody in their crew; people who hide their activity are left out.
    """
    from apps.community import services as community

    if not can_see_others(viewer):
        return {"visible": False, "rows": []}
    start = month_start(timezone.localdate())
    anchors = [viewer] + [p for p in _crew_profiles(viewer) if not p.hide_activity]
    rows = []
    for anchor in anchors:
        members = {anchor.pk} | community.crew_ids(anchor)
        open_ids = [
            p.pk
            for p in Profile.objects.filter(pk__in=members, removed_at__isnull=True)
            if not p.hide_activity
        ]
        total = sum(visit_days(open_ids, start).values())
        rows.append(
            {
                "label": "My crew" if anchor.pk == viewer.pk else f"@{anchor.username}'s crew",
                "people": len(open_ids),
                "visits": total,
                "mine": anchor.pk == viewer.pk,
            }
        )
    rows.sort(key=lambda r: (-r["visits"], r["label"]))
    return {"visible": True, "rows": rows}


# --- Meet-up reliability (private to the person) ---


def meetup_reliability(profile: Profile) -> dict | None:
    """
    "You showed up 9 of 10 times": of the past meet-ups held at a gym that I joined, how
    many days I also checked in at that gym. Only for the person themself.
    """
    today = timezone.localdate()
    names = {
        g.name.lower(): g
        for g in Gym.objects.filter(pk__in=GymLink.objects.filter(profile=profile).values("gym_id"))
    }
    if not names:
        return None
    joined = 0
    came = 0
    for join in MeetupJoin.objects.filter(
        profile=profile, post__kind=PostKind.MEETUP, post__starts_at__date__lt=today
    ).select_related("post"):
        gym = names.get(join.post.place.strip().lower())
        if gym is None:
            continue
        joined += 1
        day = timezone.localtime(join.post.starts_at).date()
        if WeekTally.objects.filter(profile=profile, gym=gym, day=day).exists():
            came += 1
    return {"joined": joined, "came": came} if joined else None
