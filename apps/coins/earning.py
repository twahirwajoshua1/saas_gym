"""
Working out who has earned which coins (decision 0053).

Nothing earns at the moment it happens. Once a night, `settle()` looks at the
real records of the last weeks (check-ins, classes marked as came, sessions,
paid memberships, message taps) and works out every coin that should exist.
It adds what is missing and reverses what no longer holds, for example a
renewal whose payment was reversed. Every entry has a source ("checkin:812"),
so running it twice never pays twice.

Every rule of decision 0053 is here (question 41 settled 2026-12-24):
a coach-confirmed record is a personal-record post a coach confirmed; a
challenge is finished by posting an entry before it closes; a coach's reliable
week is 3+ sessions with clients who came and none called off by the coach;
a clean shift is one where the cash counted at closing equals the cash recorded.
"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.attendance.models import CheckIn, CheckInMethod
from apps.billing.models import Allocation, ShiftClose
from apps.classes.models import Booking, ClassCoach, PersonalSession
from apps.coins.models import CoinEntry, MessageTap, Rule, TapReason, WeeklyPromise
from apps.community.models import Crew, Post, PostKind, Verification
from apps.corporate.models import CorporateVisit, VisitMethod
from apps.gyms.models import Gym
from apps.massage.models import BookingStatus, MassageBooking
from apps.members.models import DurationUnit, Member, MemberPhoto, Membership

WINDOW_DAYS = 45  # how far back each night looks again
STREAK_COINS = {4: 50, 12: 150, 52: 500}
DESK_SCANS_PER_DAY = 25  # 2 coins each: at most 50 coins a shift
INVITES_PAID_PER_MONTH = 5
TAP_COUNTS_FOR_DAYS = 7
CREW_MINUTES = 30

# Rules whose entries are looked at again each night and reversed if their
# record no longer holds. Milestones (streaks, first visit) are never taken back.
REVIEWED = {
    Rule.CHECK_IN,
    Rule.CLASS,
    Rule.TRAINER_SESSION,
    Rule.COACH_SESSION,
    Rule.CLASS_TAUGHT,
    Rule.MASSAGE,
    Rule.RENEWED_AFTER_MESSAGE,
    Rule.LAPSED_BACK,
    Rule.NEW_MEMBER,
    Rule.DAY_PASS,
    Rule.DESK_SCAN,
    Rule.RECORD,
    Rule.CLEAN_SHIFT,
}
RELIABLE_RUNS = {4: 50, 12: 150, 52: 500}
RELIABLE_MIN_SESSIONS = 3
CLEAN_MONTH_MIN_SHIFTS = 8


@dataclass(frozen=True)
class Due:
    person_id: int
    rule: str
    source: str
    coins: int
    gym_id: int | None
    on: date
    note: str = ""


def monday(day: date) -> date:
    return day - timedelta(days=day.weekday())


class _Collector:
    def __init__(self):
        self.due: dict[tuple, Due] = {}

    def add(self, person_id, rule, source, coins, gym_id, on, note=""):
        if person_id is None or coins == 0:
            return
        key = (person_id, rule, source)
        self.due.setdefault(key, Due(person_id, rule, source, coins, gym_id, on, note[:200]))


# --- Reading the records ---------------------------------------------------------


@dataclass
class Visit:
    person_id: int
    gym_id: int
    branch_id: int
    at: datetime
    on: date
    source: str


def _visits(gym: Gym, since: date, until: date) -> list[Visit]:
    """Members' check-ins and company employees' visits at one gym."""
    found = [
        Visit(
            c.member.person_id,
            gym.id,
            c.branch_id,
            c.checked_in_at,
            c.checked_in_on,
            f"checkin:{c.id}",
        )
        for c in CheckIn.objects.for_gym(gym)
        .filter(checked_in_on__range=(since, until))
        .select_related("member")
    ]
    found += [
        Visit(
            v.employee.person_id,
            gym.id,
            v.branch_id,
            v.checked_in_at,
            v.checked_in_on,
            f"visit:{v.id}",
        )
        for v in CorporateVisit.objects.for_gym(gym)
        .filter(checked_in_on__range=(since, until))
        .select_related("employee")
    ]
    return found


def _paid_membership_ids(gym: Gym, memberships) -> set[int]:
    """Memberships with money received on their invoice, from a payment not reversed."""
    ids = [m.id for m in memberships]
    if not ids:
        return set()
    paid = (
        Allocation.objects.for_gym(gym)
        .filter(invoice__lines__membership_id__in=ids, payment__reversal__isnull=True)
        .values_list("invoice__lines__membership_id", flat=True)
    )
    return set(paid)


def _is_month_or_longer(m: Membership) -> bool:
    days = {
        DurationUnit.DAY: 1,
        DurationUnit.WEEK: 7,
        DurationUnit.MONTH: 30,
        DurationUnit.YEAR: 365,
    }
    return m.duration_count * days.get(m.duration_unit, 0) >= 28


# --- The rules, one gym at a time ------------------------------------------------


def _gym_rules(gym: Gym, since: date, until: date, out: _Collector) -> None:
    visits = _visits(gym, since, until)

    # Check-in: 10, once a day per person (counted across gyms by the source of the first).
    for v in visits:
        out.add(v.person_id, Rule.CHECK_IN, f"day:{v.on.isoformat()}", 10, gym.id, v.on, gym.name)

    visited = {(v.person_id, v.on) for v in visits}

    # Class attended: 10, once a day. The coach: 10 + 5 a person (decision 0053).
    came = (
        Booking.objects.for_gym(gym)
        .filter(came_at__isnull=False, session__held_on__range=(since, until))
        .select_related("member", "session", "session__class_type", "session__trainer__staff")
    )
    per_session = defaultdict(list)
    for b in came:
        out.add(
            b.member.person_id,
            Rule.CLASS,
            f"day:{b.session.held_on}",
            10,
            gym.id,
            b.session.held_on,
            b.session.class_type.name,
        )
        per_session[b.session].append(b)
    helpers = defaultdict(list)
    for h in (
        ClassCoach.objects.for_gym(gym)
        .filter(session__in=list(per_session))
        .select_related("trainer__staff")
    ):
        helpers[h.session_id].append(h.trainer.staff.person_id)
    for session, bookings in per_session.items():
        if not session.trainer_id or session.cancelled_at is not None:
            continue
        # One coach: 10 + 5 a person. Two or more: each 10 + 2 a person (decision 0053).
        coaches = [session.trainer.staff.person_id, *helpers[session.id]]
        each = 10 + (2 if len(coaches) > 1 else 5) * len(bookings)
        for person_id in coaches:
            out.add(
                person_id,
                Rule.CLASS_TAUGHT,
                f"class:{session.id}",
                each,
                gym.id,
                session.held_on,
                f"{session.class_type.name}: {len(bookings)} came",
            )

    # Personal trainer sessions count only when the client checked in that day.
    # The coach also earns 10 when the same client comes back within 30 days.
    seen = visited | {(v.person_id, v.on) for v in _visits(gym, since - timedelta(days=30), since)}
    sessions = (
        PersonalSession.objects.for_gym(gym)
        .filter(cancelled_at__isnull=True, held_on__range=(since - timedelta(days=30), until))
        .select_related("member", "trainer__staff")
        .order_by("held_on", "starts_at")
    )
    last_with = {}
    for s in sessions:
        client = s.member.person_id
        if (client, s.held_on) not in seen:
            continue
        pair = (s.trainer_id, s.member_id)
        before, last_with[pair] = last_with.get(pair), s.held_on
        if s.held_on < since:
            continue
        coach = s.trainer.staff.person_id
        out.add(client, Rule.TRAINER_SESSION, f"day:{s.held_on}", 10, gym.id, s.held_on, gym.name)
        out.add(coach, Rule.COACH_SESSION, f"pt:{s.id}", 10, gym.id, s.held_on, s.member.full_name)
        if before and before != s.held_on and (s.held_on - before).days <= 30:
            out.add(
                coach,
                Rule.CLIENT_AGAIN,
                f"again:{s.trainer_id}:{s.member_id}:{s.held_on:%Y-%m}",
                10,
                gym.id,
                s.held_on,
                s.member.full_name,
            )

    # Massage given (marked done by the gym): 10 to the therapist.
    for m in (
        MassageBooking.objects.for_gym(gym)
        .filter(status=BookingStatus.DONE, held_on__range=(since, until))
        .select_related("masseuse__staff")
    ):
        out.add(
            m.masseuse.staff.person_id,
            Rule.MASSAGE,
            f"massage:{m.id}",
            10,
            gym.id,
            m.held_on,
            m.type_name,
        )

    # The desk: 2 a card or QR scanned at her desk, at most 25 scans a day.
    # Manual check-ins and members scanning themselves earn nothing.
    scans = defaultdict(int)
    desk = list(
        CheckIn.objects.for_gym(gym)
        .filter(
            checked_in_on__range=(since, until), method=CheckInMethod.QR, admitted_by__isnull=False
        )
        .order_by("checked_in_at")
    ) + list(
        CorporateVisit.objects.for_gym(gym)
        .filter(
            checked_in_on__range=(since, until), method=VisitMethod.PHONE, admitted_by__isnull=False
        )
        .order_by("checked_in_at")
    )
    for row in sorted(desk, key=lambda r: r.checked_in_at):
        key = (row.admitted_by_id, row.checked_in_on)
        if scans[key] >= DESK_SCANS_PER_DAY:
            continue
        scans[key] += 1
        kind = "checkin" if isinstance(row, CheckIn) else "visit"
        out.add(
            row.admitted_by_id, Rule.DESK_SCAN, f"{kind}:{row.id}", 2, gym.id, row.checked_in_on
        )

    _sales_rules(gym, since, until, out)
    _profile_and_birthday(gym, since, until, visits, out)
    _coach_weeks(gym, since, until, out)
    _shifts(gym, since, until, out)


def _sales_rules(gym: Gym, since: date, until: date, out: _Collector) -> None:
    memberships = list(
        Membership.objects.for_gym(gym)
        .filter(created_at__date__range=(since, until), cancelled_at__isnull=True)
        .select_related("member")
    )
    paid = _paid_membership_ids(gym, memberships)

    for m in memberships:
        if m.id not in paid:
            continue
        on = m.created_at.date()
        if m.duration_unit == DurationUnit.DAY and m.duration_count == 1 and m.sold_by_id:
            out.add(
                m.sold_by_id, Rule.DAY_PASS, f"membership:{m.id}", 5, gym.id, on, m.member.full_name
            )

    # A new member who pays: 40 to whoever registered them, on their first paid membership.
    first_paid = {}
    for m in sorted(memberships, key=lambda x: x.created_at):
        if m.id in paid and m.member_id not in first_paid:
            first_paid[m.member_id] = m
    for member_id, m in first_paid.items():
        member = m.member
        earlier = Membership.objects.for_gym(gym).filter(
            member_id=member_id, created_at__lt=m.created_at
        )
        if member.registered_by_id and not (_paid_membership_ids(gym, earlier)):
            out.add(
                member.registered_by_id,
                Rule.NEW_MEMBER,
                f"member:{member_id}",
                40,
                gym.id,
                m.created_at.date(),
                member.full_name,
            )
        # The friend who invited them: 100 when they pay a month or more (5 a month).
        if (
            member.invited_by_id
            and _is_month_or_longer(m)
            and not _paid_membership_ids(gym, earlier)
        ):
            inviter = member.invited_by
            out.add(
                inviter.person_id,
                Rule.INVITED_FRIEND_PAID,
                f"member:{member_id}",
                100,
                gym.id,
                m.created_at.date(),
                member.full_name,
            )

    # Renewals and returns after a message: the last tap before it gets the coins.
    for m in memberships:
        if m.id not in paid:
            continue
        tap = (
            MessageTap.objects.for_gym(gym)
            .filter(
                member_id=m.member_id,
                at__lte=m.created_at,
                at__gte=m.created_at - timedelta(days=TAP_COUNTS_FOR_DAYS),
                reason__in=[TapReason.ENDING, TapReason.LAPSED],
            )
            .order_by("-at")
            .first()
        )
        if tap:
            rule, coins = (
                (Rule.LAPSED_BACK, 60)
                if tap.reason == TapReason.LAPSED
                else (Rule.RENEWED_AFTER_MESSAGE, 20)
            )
            out.add(
                tap.by_id,
                rule,
                f"tap:{tap.id}",
                coins,
                gym.id,
                m.created_at.date(),
                m.member.full_name,
            )

    for tap in (
        MessageTap.objects.for_gym(gym)
        .filter(
            reason=TapReason.QUIET,
            at__date__range=(since - timedelta(days=TAP_COUNTS_FOR_DAYS), until),
        )
        .select_related("member")
    ):
        came = (
            CheckIn.objects.for_gym(gym)
            .filter(
                member_id=tap.member_id,
                checked_in_at__gt=tap.at,
                checked_in_at__lte=tap.at + timedelta(days=TAP_COUNTS_FOR_DAYS),
            )
            .order_by("checked_in_at")
            .first()
        )
        later_tap = MessageTap.objects.for_gym(gym).filter(
            member_id=tap.member_id, at__gt=tap.at, at__lt=came.checked_in_at if came else tap.at
        )
        if came and not later_tap.exists():
            out.add(
                tap.by_id,
                Rule.QUIET_BACK,
                f"tap:{tap.id}",
                30,
                gym.id,
                came.checked_in_on,
                tap.member.full_name,
            )


def _profile_and_birthday(gym, since, until, visits, out):
    by_person = defaultdict(list)
    for v in visits:
        by_person[v.person_id].append(v)
    members = Member.objects.for_gym(gym).filter(person_id__in=by_person).select_related("person")
    photos = set(
        MemberPhoto.objects.for_gym(gym)
        .filter(member__in=members)
        .values_list("member_id", flat=True)
    )
    for member in members:
        person = member.person
        complete = (
            member.id in photos
            and member.gender
            and member.date_of_birth
            and member.emergency_contact_name
            and member.emergency_contact_phone
            and person.email_confirmed
        )
        if complete:
            out.add(person.id, Rule.PROFILE, "profile", 20, gym.id, until)
        if member.date_of_birth:
            for v in by_person[person.id]:
                try:
                    birthday = member.date_of_birth.replace(year=v.on.year)
                except ValueError:  # 29 February
                    birthday = date(v.on.year, 3, 1)
                if monday(birthday) == monday(v.on):
                    out.add(person.id, Rule.BIRTHDAY, f"year:{v.on.year}", 20, gym.id, v.on)


def _coach_weeks(gym: Gym, since: date, until: date, out: _Collector) -> None:
    """
    Coaches: a reliable week (3+ sessions with clients who came, none called off
    by the coach) pays 10, and 4, 12 or 52 of them in a row 50, 150, 500. A client
    who trains with the same coach 4 weeks running pays the coach 20.
    """
    this_week = monday(until)
    start = monday(since) - timedelta(weeks=52)
    visited = {(v.person_id, v.on) for v in _visits(gym, start, until)}
    held = defaultdict(set)  # (coach person, week) -> session ids with a client who came
    called_off = set()  # (coach person, week)
    client_weeks = defaultdict(set)  # (coach person, member id) -> weeks
    names = {}
    for s in (
        PersonalSession.objects.for_gym(gym)
        .filter(held_on__range=(start, until))
        .select_related("member", "trainer__staff")
    ):
        coach = s.trainer.staff.person_id
        week = monday(s.held_on)
        if s.cancelled_at is not None:
            if s.cancelled_by_id == coach:
                called_off.add((coach, week))
            continue
        if (s.member.person_id, s.held_on) in visited:
            held[(coach, week)].add(s.id)
            client_weeks[(coach, s.member_id)].add(week)
            names[s.member_id] = s.member.full_name
    coaches = {coach for coach, _ in held} | {coach for coach, _ in called_off}
    for coach in coaches:
        week, run = start, 0
        while week < this_week:
            good = (
                len(held.get((coach, week), ())) >= RELIABLE_MIN_SESSIONS
                and (coach, week) not in called_off
            )
            run = run + 1 if good else 0
            end = week + timedelta(days=6)
            if good and end >= since:
                out.add(coach, Rule.RELIABLE_WEEK, f"week:{week}", 10, gym.id, end)
                if run in RELIABLE_RUNS:
                    out.add(
                        coach,
                        Rule.RELIABLE_RUN,
                        f"run{run}:{week}",
                        RELIABLE_RUNS[run],
                        gym.id,
                        end,
                        f"{run} reliable weeks in a row",
                    )
            week += timedelta(days=7)
    for (coach, member_id), weeks in client_weeks.items():
        run, week = 0, start
        while week < this_week:
            run = run + 1 if week in weeks else 0
            end = week + timedelta(days=6)
            if run == 4 and end >= since:
                out.add(
                    coach,
                    Rule.CLIENT_RUN,
                    f"client:{member_id}:{week}",
                    20,
                    gym.id,
                    end,
                    names.get(member_id, ""),
                )
            week += timedelta(days=7)


def _shifts(gym: Gym, since: date, until: date, out: _Collector) -> None:
    """A shift closed with the cash counted exactly: 10. A month of them (8 or more): 50."""
    first_month = since.replace(day=1)
    by_month = defaultdict(list)
    for close in ShiftClose.objects.for_gym(gym).filter(closed_at__date__gte=first_month):
        day = timezone.localdate(close.closed_at)
        by_month[(close.person_id, day.replace(day=1))].append(close)
        if close.cash_difference_rwf == 0 and since <= day <= until:
            out.add(close.person_id, Rule.CLEAN_SHIFT, f"shift:{close.id}", 10, gym.id, day)
    this_month = until.replace(day=1)
    for (person_id, month), closes in by_month.items():
        if month >= this_month or len(closes) < CLEAN_MONTH_MIN_SHIFTS:
            continue
        if all(c.cash_difference_rwf == 0 for c in closes):
            last = max(timezone.localdate(c.closed_at) for c in closes)
            out.add(person_id, Rule.CLEAN_MONTH, f"month:{month:%Y-%m}", 50, gym.id, last)


def _community_rules(since: date, until: date, out: _Collector) -> None:
    """
    A personal record confirmed by a coach: 20, once a week. A challenge finished
    (an entry posted before it closed): 30 per challenge.
    """
    confirmed = (
        Verification.objects.filter(
            withdrawn_at__isnull=True,
            created_at__date__range=(since, until),
            post__kind=PostKind.RECORD,
            post__deleted_at__isnull=True,
            post__hidden_at__isnull=True,
        )
        .select_related("post__author")
        .order_by("created_at")
    )
    for v in confirmed:
        person_id = v.post.author.person_id
        on = timezone.localdate(v.created_at)
        out.add(person_id, Rule.RECORD, f"week:{monday(on)}", 20, v.post.author.gym_id, on)
    entries = (
        Post.objects.filter(
            kind=PostKind.ENTRY,
            deleted_at__isnull=True,
            hidden_at__isnull=True,
            created_at__date__range=(since, until),
            challenge__isnull=False,
        )
        .select_related("author", "challenge")
        .order_by("created_at")
    )
    for entry in entries:
        posted = timezone.localdate(entry.created_at)
        closes = entry.challenge.ends_on
        if closes is not None and posted > closes:
            continue
        out.add(
            entry.author.person_id,
            Rule.CHALLENGE,
            f"challenge:{entry.challenge_id}",
            30,
            entry.author.gym_id,
            posted,
            entry.challenge.text[:80],
        )


# --- Rules across every gym a person uses -----------------------------------------


def _person_rules(visits: list[Visit], since: date, until: date, out: _Collector) -> None:
    by_person = defaultdict(list)
    for v in visits:
        by_person[v.person_id].append(v)
    promises = defaultdict(list)
    for p in WeeklyPromise.objects.filter(person_id__in=by_person).order_by("from_week", "id"):
        promises[p.person_id].append(p)
    this_week = monday(until)

    for person_id, theirs in by_person.items():
        theirs.sort(key=lambda v: v.at)
        days = sorted({v.on for v in theirs})

        # First visit ever (anywhere): 20. The gym it happened at.
        first = theirs[0]
        if since <= first.on <= until and not _came_before(person_id, first.on):
            out.add(person_id, Rule.FIRST_VISIT, "first", 20, first.gym_id, first.on)
            # Invited friend's first visit: 50 to the friend.
            if Member.objects.filter(person_id=person_id, invited_by__isnull=False).exists():
                out.add(person_id, Rule.INVITED_FIRST_VISIT, "first", 50, first.gym_id, first.on)

        # Back after 3+ weeks away: paid on the second visit within 2 weeks; once per 3 months.
        for i in range(1, len(days)):
            gap = (days[i] - days[i - 1]).days
            if gap < 21 or not (since <= days[i] <= until):
                continue
            second = next((d for d in days[i + 1 :] if (d - days[i]).days <= 14), None)
            if second and second <= until and not _back_lately(person_id, second):
                gym_id = next(v.gym_id for v in theirs if v.on == second)
                out.add(person_id, Rule.BACK, f"back:{days[i]}", 20, gym_id, second)

        # Weekly promise kept, and weeks in a row.
        if promises[person_id]:
            _weeks(person_id, promises[person_id], set(days), since, this_week, theirs, out)


def _came_before(person_id: int, day: date) -> bool:
    """Any visit before `day`, however long ago, at any gym (the loaded history is one year)."""
    return (
        CheckIn.objects.filter(member__person_id=person_id, checked_in_on__lt=day).exists()
        or CorporateVisit.objects.filter(
            employee__person_id=person_id, checked_in_on__lt=day
        ).exists()
    )


def _back_lately(person_id: int, on: date) -> bool:
    return CoinEntry.objects.filter(
        person_id=person_id, rule=Rule.BACK, earned_on__gt=on - timedelta(days=90), earned_on__lt=on
    ).exists()


def _promise_for(promises, week: date):
    chosen = None
    for p in promises:
        if p.from_week <= week:
            chosen = p
    return chosen


def _weeks(person_id, promises, days, since, this_week, visits, out):
    start = monday(promises[0].from_week)
    week, run = start, 0
    gym_id = visits[-1].gym_id
    while week < this_week:  # only finished weeks
        promise = _promise_for(promises, week)
        came = sum(1 for d in days if week <= d < week + timedelta(days=7))
        if promise and came >= promise.visits:
            run += 1
            end = week + timedelta(days=6)
            if end >= since:
                out.add(
                    person_id,
                    Rule.WEEK_KEPT,
                    f"week:{week}",
                    10 * promise.visits,
                    gym_id,
                    end,
                    f"{came} of {promise.visits} visits",
                )
                if run in STREAK_COINS:
                    out.add(
                        person_id,
                        Rule.STREAK,
                        f"streak{run}:{week}",
                        STREAK_COINS[run],
                        gym_id,
                        end,
                        f"{run} weeks in a row",
                    )
        else:
            run = 0
        week += timedelta(days=7)


def _crews(visits: list[Visit], since: date, until: date, out: _Collector) -> None:
    """5 coins each when crew mates check in at the same branch within 30 minutes; 1 a day."""
    by_day_branch = defaultdict(list)
    for v in visits:
        if since <= v.on <= until:
            by_day_branch[(v.on, v.gym_id, v.branch_id)].append(v)
    crew_mates = defaultdict(set)
    for crew in Crew.objects.prefetch_related("members__profile"):
        people = {m.profile.person_id for m in crew.members.all()}
        for p in people:
            crew_mates[p] |= people - {p}
    for (on, gym_id, _branch), here in by_day_branch.items():
        for a in here:
            for b in here:
                if (
                    b.person_id in crew_mates.get(a.person_id, ())
                    and abs((a.at - b.at).total_seconds()) <= CREW_MINUTES * 60
                ):
                    out.add(a.person_id, Rule.CREW, f"day:{on}", 5, gym_id, on)


# --- Putting it in the wallets ---------------------------------------------------


@dataclass
class Settled:
    added: int = 0
    reversed: int = 0


@transaction.atomic
def settle(today: date, days: int = WINDOW_DAYS) -> Settled:
    """Add every coin that is due and reverse any that no longer holds. Safe to run twice."""
    until = today
    since = today - timedelta(days=days)
    out = _Collector()
    # Earlier visits are needed for first visit, back after a gap and weeks in a row.
    history_from = since - timedelta(days=380)
    all_visits = []
    for gym in Gym.objects.filter(is_active=True):
        _gym_rules(gym, since, until, out)
        all_visits += _visits(gym, history_from, until)
    _person_rules(all_visits, since, until, out)
    _crews(all_visits, since, until, out)
    _community_rules(since, until, out)

    done = Settled()
    existing = {
        (e.person_id, e.rule, e.source): e
        for e in CoinEntry.objects.filter(
            Q(earned_on__gte=since) | Q(source__in=["first", "profile"])
        ).select_related("reversed_by")
    }
    for key, due in out.due.items():
        if key in existing:
            continue
        if CoinEntry.objects.filter(
            person_id=due.person_id, rule=due.rule, source=due.source
        ).exists():
            continue
        CoinEntry.objects.create(
            person_id=due.person_id,
            coins=due.coins,
            rule=due.rule,
            source=due.source,
            gym_id=due.gym_id,
            earned_on=due.on,
            note=due.note,
        )
        done.added += 1
    for key, entry in existing.items():
        if entry.rule not in REVIEWED or entry.coins <= 0 or key in out.due:
            continue
        if entry.earned_on < since or hasattr_reversal(entry):
            continue
        reverse(entry, "Its record no longer counts (cancelled or reversed).")
        done.reversed += 1
    return done


def hasattr_reversal(entry: CoinEntry) -> bool:
    try:
        return entry.reversed_by is not None
    except CoinEntry.DoesNotExist:
        return False


def reverse(entry: CoinEntry, why: str) -> CoinEntry:
    return CoinEntry.objects.create(
        person_id=entry.person_id,
        coins=-entry.coins,
        rule=Rule.REVERSAL,
        source=f"entry:{entry.id}",
        gym_id=entry.gym_id,
        earned_on=entry.earned_on,
        note=why[:200],
        reverses=entry,
    )
