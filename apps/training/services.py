"""
The training record: all the rules in one place.

Members write their own plans, sets, swims and weights. A trainer (or manager)
may also write a plan for a member. Screens only collect what was typed.
"""

import io
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Max
from django.utils import timezone
from PIL import Image

from apps.attendance.models import CheckIn
from apps.gyms.models import Role, StaffAssignment
from apps.gyms.permissions import CHECK_IN_ROLES, require_role
from apps.members.models import Member
from apps.members.services import InvalidDetails
from apps.training.models import (
    ActivityKind,
    ActivityLog,
    BodyGoal,
    Exercise,
    MuscleGroup,
    PlanExercise,
    SetLog,
    WeightLog,
    WeightSource,
    WorkoutPlan,
    WorkoutSession,
)

MAX_PLANS = 20
MAX_EXERCISES = 30


def key_of(name: str) -> str:
    """How exercise names are matched: capitals and extra spaces do not matter."""
    return " ".join((name or "").lower().split())


def _clean(value: str, field: str, limit: int) -> str:
    value = " ".join((value or "").split())
    if not value:
        raise InvalidDetails(field, "required")
    return value[:limit]


def _decimal(value, field: str, low: str, high: str, places: int = 2) -> Decimal:
    try:
        number = Decimal(str(value).replace(",", ".").strip())
    except (InvalidOperation, ValueError, AttributeError) as error:
        raise InvalidDetails(field, "invalid") from error
    if not Decimal(low) <= number <= Decimal(high):
        raise InvalidDetails(field, "out_of_range")
    return number.quantize(Decimal(1).scaleb(-places))


def _whole(value, field: str, low: int, high: int) -> int:
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError) as error:
        raise InvalidDetails(field, "invalid") from error
    if not low <= number <= high:
        raise InvalidDetails(field, "out_of_range")
    return number


# --- Plans ---------------------------------------------------------------------


def plans_for(member: Member):
    return (
        WorkoutPlan.objects.for_gym(member.gym)
        .filter(member=member, is_active=True)
        .prefetch_related("exercises")
    )


def last_done_by_plan(member: Member) -> dict[int, date]:
    """The last day the member started a workout from each of their plans."""
    rows = (
        WorkoutSession.objects.for_gym(member.gym)
        .filter(member=member, plan__isnull=False)
        .values("plan_id")
        .annotate(last=Max("started_at"))
    )
    return {row["plan_id"]: timezone.localtime(row["last"]).date() for row in rows}


@transaction.atomic
def save_plan(
    *,
    member: Member,
    name: str,
    exercises: list[dict],
    plan: WorkoutPlan | None = None,
    by: StaffAssignment | None = None,
) -> WorkoutPlan:
    """
    Write or replace a plan. `exercises` is a list of {name, sets, reps, kg}.

    The member may write their own. A trainer or manager may write one for them
    (pass `by`); it is marked as theirs.
    """
    if by is not None:
        require_role(by, CHECK_IN_ROLES)
        if by.gym_id != member.gym_id:
            raise InvalidDetails("gym", "other_gym")
    name = _clean(name, "name", 60)
    rows = [row for row in exercises if (row.get("name") or "").strip()]
    if not rows:
        raise InvalidDetails("exercises", "required")
    if len(rows) > MAX_EXERCISES:
        raise InvalidDetails("exercises", "too_many")
    if plan is None:
        if plans_for(member).count() >= MAX_PLANS:
            raise InvalidDetails("plans", "too_many")
        plan = WorkoutPlan(gym=member.gym, member=member)
    elif plan.member_id != member.pk:
        raise InvalidDetails("plan", "not_yours")
    plan.name = name
    if by is not None:
        plan.made_by = by.person
    plan.save()
    plan.exercises.all().delete()
    library = {key_of(e.name): e for e in Exercise.objects.filter(is_active=True)}
    for position, row in enumerate(rows):
        kg = (str(row.get("kg") or "")).strip()
        name = _clean(row["name"], "exercises", 60)
        PlanExercise.objects.create(
            gym=member.gym,
            plan=plan,
            name=name,
            exercise=library.get(key_of(name)),
            sets=_whole(row.get("sets") or 3, "sets", 1, 20),
            reps=_whole(row.get("reps") or 10, "reps", 1, 200),
            kg=_decimal(kg, "kg", "0", "600") if kg else None,
            position=position,
        )
    return plan


def archive_plan(*, member: Member, plan: WorkoutPlan) -> None:
    if plan.member_id != member.pk:
        raise InvalidDetails("plan", "not_yours")
    plan.is_active = False
    plan.save(update_fields=["is_active"])


# --- Lifting -------------------------------------------------------------------


def open_session(
    member: Member, plan: WorkoutPlan | None = None, title: str = ""
) -> WorkoutSession:
    """Today's unfinished session, or a new one. Several in one day is fine."""
    today = timezone.localdate()
    existing = (
        WorkoutSession.objects.for_gym(member.gym)
        .filter(member=member, finished_at__isnull=True, started_at__date=today, plan=plan)
        .first()
    )
    if existing:
        return existing
    if plan is not None and plan.member_id != member.pk:
        raise InvalidDetails("plan", "not_yours")
    return WorkoutSession.objects.create(
        gym=member.gym, member=member, plan=plan, title=(plan.name if plan else title)[:60]
    )


@dataclass
class LastTime:
    kg: Decimal
    reps: int
    sets: int
    on: date


def last_time(
    member: Member, exercise: str, *, before: WorkoutSession | None = None
) -> LastTime | None:
    """What the member did on this exercise last time: the heaviest set of the previous session."""
    wanted = key_of(exercise)
    rows = (
        SetLog.objects.for_gym(member.gym)
        .filter(member=member)
        .select_related("workout")
        .order_by("-done_at")
    )
    if before is not None:
        rows = rows.exclude(workout=before)
    by_session: dict[int, list[SetLog]] = {}
    order: list[int] = []
    for row in rows[:600]:
        if key_of(row.exercise) != wanted:
            continue
        if row.workout_id not in by_session:
            order.append(row.workout_id)
        by_session.setdefault(row.workout_id, []).append(row)
        if len(order) >= 1 and len(by_session) > 1:
            break
    if not order:
        return None
    sets = by_session[order[0]]
    top = max(sets, key=lambda s: (s.kg, s.reps))
    return LastTime(top.kg, top.reps, len(sets), top.done_at.date())


def best_kg(
    member: Member, exercise: str, *, before: WorkoutSession | None = None
) -> Decimal | None:
    wanted = key_of(exercise)
    rows = SetLog.objects.for_gym(member.gym).filter(member=member)
    if before is not None:
        rows = rows.exclude(workout=before)
    heaviest = [row.kg for row in rows if key_of(row.exercise) == wanted]
    return max(heaviest) if heaviest else None


@dataclass
class LoggedSet:
    row: SetLog
    new_best: bool


def log_set(
    *, member: Member, workout: WorkoutSession, exercise: str, kg, reps, set_no: int | None = None
) -> LoggedSet:
    """Write one set. A set heavier than anything before on this exercise is a new best."""
    if workout.member_id != member.pk:
        raise InvalidDetails("workout", "not_yours")
    if workout.finished_at is not None:
        raise InvalidDetails("workout", "finished")
    name = _clean(exercise, "exercise", 60)
    weight = _decimal(kg if str(kg).strip() else "0", "kg", "0", "600")
    count = _whole(reps, "reps", 1, 500)
    earlier = best_kg(member, name, before=workout)
    already_this_session = [s.kg for s in workout.sets.all() if key_of(s.exercise) == key_of(name)]
    number = set_no or len(already_this_session) + 1
    row = SetLog.objects.create(
        gym=member.gym,
        workout=workout,
        member=member,
        exercise=name,
        set_no=number,
        kg=weight,
        reps=count,
    )
    new_best = (
        weight > 0
        and earlier is not None
        and weight > earlier
        and weight > max(already_this_session or [Decimal("0")])
    )
    return LoggedSet(row, new_best)


def remove_set(*, member: Member, row: SetLog) -> None:
    if row.member_id != member.pk:
        raise InvalidDetails("set", "not_yours")
    row.delete()


def finish_session(*, member: Member, workout: WorkoutSession) -> WorkoutSession:
    if workout.member_id != member.pk:
        raise InvalidDetails("workout", "not_yours")
    if workout.finished_at is None:
        workout.finished_at = timezone.now()
        workout.save(update_fields=["finished_at"])
    return workout


def exercise_names(member: Member) -> list[str]:
    """The library first, then exercises the member has done, for a suggestion list."""
    seen: dict[str, str] = {}
    for name in Exercise.objects.filter(is_active=True).values_list("name", flat=True):
        seen.setdefault(key_of(name), name)
    for name in (
        SetLog.objects.for_gym(member.gym).filter(member=member).values_list("exercise", flat=True)
    ):
        seen.setdefault(key_of(name), name)
    return sorted(seen.values(), key=str.lower)


def exercise_history(member: Member, exercise: str) -> list[tuple[date, Decimal]]:
    """The heaviest set on each day, oldest first, for a progress line."""
    wanted = key_of(exercise)
    top: dict[date, Decimal] = {}
    for row in SetLog.objects.for_gym(member.gym).filter(member=member):
        if key_of(row.exercise) == wanted:
            day = timezone.localtime(row.done_at).date()
            top[day] = max(top.get(day, Decimal("0")), row.kg)
    return sorted(top.items())


def lifts_summary(member: Member, today: date | None = None) -> list[dict]:
    """
    Each exercise the member does: best kg, last kg, and how it has moved.
    "gain" compares today's best with the best before the last 30 days; it is
    None when the exercise is newer than that.
    """
    cutoff = (today or timezone.localdate()) - timedelta(days=30)
    out = []
    for name in exercise_names(member):
        history = exercise_history(member, name)
        if not history:
            continue
        best = max(kg for _, kg in history)
        before = [kg for day, kg in history if day < cutoff]
        out.append(
            {
                "name": name,
                "best": best,
                "gain": best - max(before) if before else None,
                "last": history[-1][1],
                "first": history[0][1],
                "history": history,
                "sessions": len(history),
            }
        )
    return sorted(out, key=lambda row: -row["sessions"])


# --- Swims, runs, rides --------------------------------------------------------


@dataclass
class Result:
    row: ActivityLog
    new_best: str = ""


def pace_text(row: ActivityLog) -> str:
    """The pace, in the way people of that sport say it."""
    if not row.distance_m:
        return ""
    per_metre = row.seconds / row.distance_m
    if row.kind == ActivityKind.SWIM:
        seconds = round(per_metre * 100)
        return f"{seconds // 60}:{seconds % 60:02d} / 100 m"
    if row.kind in (ActivityKind.RUN, ActivityKind.WALK, ActivityKind.ROW):
        seconds = round(per_metre * 1000)
        return f"{seconds // 60}:{seconds % 60:02d} / km"
    if row.kind == ActivityKind.BIKE:
        return f"{row.distance_m / row.seconds * 3.6:.1f} km/h"
    return ""


def duration_text(seconds: int) -> str:
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def distance_text(metres: int | None) -> str:
    if not metres:
        return ""
    return f"{metres / 1000:.2f} km".replace(".00", "") if metres >= 1000 else f"{metres} m"


def parse_duration(text) -> int:
    """'24:10' is 24 minutes 10 seconds; '1:05:30' is an hour; '45' is 45 minutes."""
    parts = str(text or "").strip().split(":")
    try:
        numbers = [int(p) for p in parts]
    except ValueError as error:
        raise InvalidDetails("time", "invalid") from error
    if len(numbers) == 1:
        total = numbers[0] * 60
    elif len(numbers) == 2:
        total = numbers[0] * 60 + numbers[1]
    elif len(numbers) == 3:
        total = numbers[0] * 3600 + numbers[1] * 60 + numbers[2]
    else:
        raise InvalidDetails("time", "invalid")
    if not 5 <= total <= 24 * 3600:
        raise InvalidDetails("time", "out_of_range")
    return total


def log_activity(
    *,
    member: Member,
    kind: str,
    time_text: str,
    distance_m=None,
    laps=None,
    lap_length_m=None,
    done_on: date | None = None,
    note: str = "",
) -> Result:
    """
    Write a swim, run, ride or anything else. For a swim, laps and the pool's
    lap length give the distance. A new best pace is told back to the member.
    """
    if kind not in ActivityKind.values:
        raise InvalidDetails("kind", "invalid")
    seconds = parse_duration(time_text)
    day = done_on or timezone.localdate()
    if day > timezone.localdate():
        raise InvalidDetails("done_on", "future")
    metres = None
    lap_count = None
    lap_len = None
    if laps not in (None, "") and lap_length_m not in (None, ""):
        lap_count = _whole(laps, "laps", 1, 500)
        lap_len = _whole(lap_length_m, "lap_length_m", 10, 100)
        metres = lap_count * lap_len
    elif distance_m not in (None, ""):
        text = str(distance_m).strip().lower().replace(",", ".")
        if text.endswith("km"):
            metres = round(float(text[:-2].strip()) * 1000)
        elif text.endswith("m"):
            metres = round(float(text[:-1].strip()))
        else:
            metres = round(float(text)) if kind == ActivityKind.SWIM else round(float(text) * 1000)
        if not 1 <= metres <= 500_000:
            raise InvalidDetails("distance", "out_of_range")
    if kind in (ActivityKind.SWIM, ActivityKind.RUN, ActivityKind.BIKE) and not metres:
        raise InvalidDetails("distance", "required")
    row = ActivityLog.objects.create(
        gym=member.gym,
        member=member,
        kind=kind,
        done_on=day,
        seconds=seconds,
        distance_m=metres,
        laps=lap_count,
        lap_length_m=lap_len,
        note=(note or "")[:120],
    )
    return Result(row, _new_best_text(member, row))


def _new_best_text(member: Member, row: ActivityLog) -> str:
    """If this is the member's fastest at about this distance, say by how much."""
    if not row.distance_m or row.kind == ActivityKind.OTHER:
        return ""
    low, high = row.distance_m * 0.8, row.distance_m * 1.2
    others = [
        o
        for o in ActivityLog.objects.for_gym(member.gym)
        .filter(member=member, kind=row.kind)
        .exclude(pk=row.pk)
        if o.distance_m and low <= o.distance_m <= high
    ]
    if not others:
        return ""
    mine = row.seconds / row.distance_m
    best = min(o.seconds / o.distance_m for o in others)
    if mine < best:
        saved = round((best - mine) * row.distance_m)
        return f"{saved} s faster than your best"
    return ""


def activities_for(member: Member, *, kind: str | None = None, limit: int = 20):
    rows = ActivityLog.objects.for_gym(member.gym).filter(member=member)
    if kind:
        rows = rows.filter(kind=kind)
    return list(rows[:limit])


def activity_totals(member: Member, since: date) -> dict:
    rows = ActivityLog.objects.for_gym(member.gym).filter(member=member, done_on__gte=since)
    totals = {"count": 0, "swim_m": 0, "run_m": 0, "bike_m": 0, "minutes": 0}
    for row in rows:
        totals["count"] += 1
        totals["minutes"] += row.seconds // 60
        if row.kind == ActivityKind.SWIM:
            totals["swim_m"] += row.distance_m or 0
        elif row.kind == ActivityKind.RUN:
            totals["run_m"] += row.distance_m or 0
        elif row.kind == ActivityKind.BIKE:
            totals["bike_m"] += row.distance_m or 0
    return totals


# --- Weight --------------------------------------------------------------------


def log_weight(
    *, member: Member, kg, on: date | None = None, source: str = WeightSource.TYPED
) -> WeightLog:
    """One weight a day; weighing again on the same day replaces it."""
    weight = _decimal(kg, "kg", "20", "400", places=1)
    day = on or timezone.localdate()
    if day > timezone.localdate():
        raise InvalidDetails("measured_on", "future")
    if source not in WeightSource.values:
        source = WeightSource.TYPED
    row, _ = WeightLog.objects.for_gym(member.gym).update_or_create(
        gym=member.gym, member=member, measured_on=day, defaults={"kg": weight, "source": source}
    )
    return row


def set_goal(*, member: Member, target_kg) -> BodyGoal:
    if str(target_kg).strip() == "":
        BodyGoal.objects.for_gym(member.gym).filter(member=member).delete()
        return None
    target = _decimal(target_kg, "target_kg", "20", "400", places=1)
    goal, _ = BodyGoal.objects.for_gym(member.gym).update_or_create(
        gym=member.gym, member=member, defaults={"target_kg": target}
    )
    return goal


@dataclass
class WeightView:
    points: list[tuple[date, Decimal]]
    trend: list[tuple[date, Decimal]]
    first: WeightLog | None
    latest: WeightLog | None
    goal: Decimal | None

    @property
    def change(self) -> Decimal | None:
        if self.first is None or self.latest is None or self.first.pk == self.latest.pk:
            return None
        return self.latest.kg - self.first.kg

    @property
    def to_go(self) -> Decimal | None:
        if self.goal is None or self.latest is None:
            return None
        return abs(self.latest.kg - self.goal)


def weight_view(member: Member) -> WeightView:
    """Weights oldest first, with a smoothed line that ignores one heavy morning."""
    rows = list(WeightLog.objects.for_gym(member.gym).filter(member=member))
    points = [(row.measured_on, row.kg) for row in rows]
    trend: list[tuple[date, Decimal]] = []
    smooth = None
    for day, kg in points:
        smooth = kg if smooth is None else smooth + (kg - smooth) * Decimal("0.3")
        trend.append((day, smooth.quantize(Decimal("0.1"))))
    goal = BodyGoal.objects.for_gym(member.gym).filter(member=member).first()
    return WeightView(
        points,
        trend,
        rows[0] if rows else None,
        rows[-1] if rows else None,
        goal.target_kg if goal else None,
    )


# --- When the gym is quiet -----------------------------------------------------


def quiet_times(gym, *, day: date, weeks: int = 8, branch=None) -> list[tuple[int, int]]:
    """
    For the weekday of `day`: the average number of members arriving in each
    hour (Kigali time), over the last few such days. [(hour, average), ...]
    Only at `branch` when one is given: another branch's crowd is not yours.
    """
    today = timezone.localdate()
    since = today - timedelta(weeks=weeks)
    counts = {hour: 0 for hour in range(5, 23)}
    days_seen: set[date] = set()
    visits = CheckIn.objects.for_gym(gym).filter(checked_in_on__gte=since)
    if branch is not None:
        visits = visits.filter(branch=branch)
    for at in visits.values_list("checked_in_at", flat=True):
        local = timezone.localtime(at)
        if local.weekday() != day.weekday() or local.date() >= today:
            continue
        days_seen.add(local.date())
        if local.hour in counts:
            counts[local.hour] += 1
    divide = max(1, len(days_seen))
    return [(hour, round(counts[hour] / divide)) for hour in sorted(counts)]


def busy_now(gym, *, minutes: int = 90, branch=None) -> int:
    """How many members came in during the last hour and a half (at `branch`, if given)."""
    since = timezone.now() - timedelta(minutes=minutes)
    visits = CheckIn.objects.for_gym(gym).filter(checked_in_at__gte=since)
    if branch is not None:
        visits = visits.filter(branch=branch)
    return visits.count()


def trained_together(member: Member, *, since: date) -> list[dict]:
    """For each friend the member invited: on how many days both came."""
    friends = list(Member.objects.for_gym(member.gym).filter(invited_by=member))
    if not friends:
        return []
    mine = set(
        CheckIn.objects.for_gym(member.gym)
        .filter(member=member, checked_in_on__gte=since)
        .values_list("checked_in_on", flat=True)
    )
    out = []
    for friend in friends:
        theirs = set(
            CheckIn.objects.for_gym(member.gym)
            .filter(member=friend, checked_in_on__gte=since)
            .values_list("checked_in_on", flat=True)
        )
        out.append({"friend": friend, "days": len(mine & theirs)})
    return sorted(out, key=lambda row: -row["days"])


def workouts_since(member: Member, since: date) -> tuple[int, int]:
    """
    Workouts started on or after a day, and the minutes of the finished ones.
    A workout left open has no end, so it counts as a workout but adds no minutes.
    """
    count = 0
    seconds = 0
    for started, finished in (
        WorkoutSession.objects.for_gym(member.gym)
        .filter(member=member, started_at__date__gte=since)
        .values_list("started_at", "finished_at")
    ):
        count += 1
        if finished and finished > started:
            seconds += int((finished - started).total_seconds())
    return count, seconds // 60


def visits_in_month(member: Member, *, today: date | None = None) -> int:
    today = today or timezone.localdate()
    return (
        CheckIn.objects.for_gym(member.gym)
        .filter(member=member, checked_in_on__year=today.year, checked_in_on__month=today.month)
        .count()
    )


_ = Role  # kept so a later staff screen can import the same names


def friends_in_today(member: Member) -> list[Member]:
    """Friends (people they invited, or who invited them) who have already checked in today."""
    linked = Member.objects.for_gym(member.gym).filter(invited_by=member)
    if member.invited_by_id:
        linked = linked | Member.objects.for_gym(member.gym).filter(pk=member.invited_by_id)
    today = timezone.localdate()
    came = set(
        CheckIn.objects.for_gym(member.gym)
        .filter(checked_in_on=today, member__in=linked)
        .values_list("member_id", flat=True)
    )
    return [m for m in linked.distinct() if m.pk in came and m.pk != member.pk]


# --- The exercise library (question 40) -------------------------------------------


def library(group: str = ""):
    found = Exercise.objects.filter(is_active=True).defer("picture")
    if group in MuscleGroup.values:
        found = found.filter(muscle_group=group)
    return found


def library_groups() -> list[tuple[str, str, int]]:
    """(code, label, how many) for each muscle group that has exercises."""
    counts = {}
    for code in Exercise.objects.filter(is_active=True).values_list("muscle_group", flat=True):
        counts[code] = counts.get(code, 0) + 1
    return [(code, label, counts[code]) for code, label in MuscleGroup.choices if code in counts]


def _require_platform(user) -> None:
    if not (user and user.is_authenticated and user.is_active and user.is_staff):
        raise PermissionDenied("Only the platform team edits the exercise library.")


@transaction.atomic
def save_exercise(
    *,
    user,
    name: str,
    muscle_group: str,
    equipment: str = "",
    how_to: str = "",
    picture: bytes | None = None,
    exercise: Exercise | None = None,
) -> Exercise:
    _require_platform(user)
    name = _clean(name, "name", 60)
    if muscle_group not in MuscleGroup.values:
        raise InvalidDetails("muscle_group", "invalid")
    clash = Exercise.objects.filter(name__iexact=name)
    if exercise is not None:
        clash = clash.exclude(pk=exercise.pk)
    if clash.exists():
        raise InvalidDetails("name", "taken")
    exercise = exercise or Exercise(created_by=user.person)
    exercise.name = name
    exercise.muscle_group = muscle_group
    exercise.equipment = " ".join((equipment or "").split())[:60]
    exercise.how_to = (how_to or "").strip()[:800]
    if picture:
        exercise.picture = _shrink_picture(picture)
    exercise.save()
    return exercise


def _shrink_picture(data: bytes) -> bytes:
    """Any picture the team uploads, as a small square-ish JPEG (or PNG/SVG kept as is)."""
    if data.lstrip()[:5] in (b"<svg ", b"<?xml"):
        raise InvalidDetails("picture", "not_a_picture")  # SVG can carry scripts; not accepted
    try:
        image = Image.open(io.BytesIO(data))
        image = image.convert("RGB")
        image.thumbnail((600, 600))
        out = io.BytesIO()
        image.save(out, "JPEG", quality=82)
        return out.getvalue()
    except Exception as error:
        raise InvalidDetails("picture", "not_a_picture") from error


@transaction.atomic
def switch_exercise(*, user, exercise: Exercise, on: bool) -> None:
    """Switched off, never deleted: plans may point at it."""
    _require_platform(user)
    exercise.is_active = on
    exercise.save(update_fields=["is_active"])


# --- Exercise videos (decision 0066) -----------------------------------------------


def _video_dir() -> Path:
    folder = Path(settings.EXERCISE_VIDEOS_DIR)
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def video_path(exercise: Exercise) -> Path | None:
    if not exercise.video_name:
        return None
    path = _video_dir() / exercise.video_name
    return path if path.is_file() else None


def _is_mp4(data: bytes) -> bool:
    """An MP4 file says "ftyp" in bytes 4 to 8."""
    return len(data) > 12 and data[4:8] == b"ftyp"


def save_exercise_video(*, user, exercise: Exercise, data: bytes) -> Exercise:
    """Attach a short MP4 clip to an exercise, replacing any earlier one. Platform only."""
    _require_platform(user)
    if not _is_mp4(data):
        raise InvalidDetails("video", "not_mp4")
    if len(data) > settings.EXERCISE_VIDEO_MAX_BYTES:
        raise InvalidDetails("video", "too_big")
    name = f"{exercise.public_id}.mp4"
    temporary = _video_dir() / (name + ".part")
    temporary.write_bytes(data)
    temporary.replace(_video_dir() / name)
    exercise.video_name = name
    exercise.save(update_fields=["video_name"])
    return exercise


def remove_exercise_video(*, user, exercise: Exercise) -> None:
    _require_platform(user)
    path = video_path(exercise)
    if path is not None:
        path.unlink()
    exercise.video_name = ""
    exercise.save(update_fields=["video_name"])


def _plain(text: str) -> str:
    return "".join(ch for ch in text.lower() if ch.isalnum())


def attach_videos_from(*, user, folder: Path) -> tuple[list[str], list[str]]:
    """
    Attach every .mp4 in a folder to the library exercise with the same name
    ("Barbell Squat.mp4", "barbell-squat.mp4" and "barbell_squat.mp4" all match
    "Barbell squat"). Returns (attached, not matched) file names.
    """
    _require_platform(user)
    by_name = {_plain(e.name): e for e in Exercise.objects.all()}
    attached, unmatched = [], []
    for path in sorted(Path(folder).glob("*.mp4")):
        exercise = by_name.get(_plain(path.stem))
        if exercise is None:
            unmatched.append(path.name)
            continue
        try:
            save_exercise_video(user=user, exercise=exercise, data=path.read_bytes())
        except InvalidDetails:
            unmatched.append(path.name)
        else:
            attached.append(path.name)
    return attached, unmatched
