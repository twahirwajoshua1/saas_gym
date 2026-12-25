"""
The member's Book, Train, Progress and Offers tabs, and the staff screens that
go with them (the gym's places, a trainer's plan for a member).

Same rules as the other screens: collect what was typed, call a function in a
services file, show the answer.
"""

from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.contrib import messages
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.attendance import services as attendance
from apps.classes import services as classes
from apps.gyms.models import Branch
from apps.gyms.permissions import CHECK_IN_ROLES, MANAGER_ROLES
from apps.gyms.tenancy import gym_required
from apps.massage import services as massage
from apps.massage.models import MassageType
from apps.memberapp import services
from apps.memberapp.views import _member_for_token, _portal, _staff_member
from apps.members import portal as member_portal
from apps.members import services as members
from apps.members.models import Service
from apps.modules import services as module_services
from apps.modules.catalog import TRAINING_CLASSES
from apps.places import services as places
from apps.places.models import Place, PlaceBooking, PlaceKind, PlaceUse
from apps.training import services as training
from apps.training.models import ActivityKind, Exercise, WorkoutPlan, WorkoutSession

ACCESS_PROBLEMS = {
    "frozen": _("Your membership is frozen on that day. Ask reception to end the freeze early."),
    "no_membership": _("You need a running membership on that day. Renew it first."),
    "": _("Your package does not include this. Ask reception."),
}
PROBLEMS = {
    ("kg", "invalid"): "That weight is not a number.",
    ("kg", "out_of_range"): "That weight does not look right. Check the number.",
    ("reps", "invalid"): "Write how many times you lifted it.",
    ("reps", "out_of_range"): "That is not a number of times we can write down.",
    ("time", "invalid"): "Write the time like 24:10 (minutes and seconds).",
    ("time", "out_of_range"): "That time does not look right.",
    ("distance", "required"): "Write how far you went, or the laps.",
    ("distance", "out_of_range"): "That distance does not look right.",
    ("laps", "invalid"): "Write the laps as a number.",
    ("exercise", "required"): "Write the name of the exercise.",
    ("name", "required"): "Give the plan a name.",
    ("exercises", "required"): "Add at least one exercise.",
    ("plans", "too_many"): "That is a lot of plans. Remove one first.",
    ("held_on", "already_booked"): "You already have this time.",
    ("held_on", "out_of_range"): "That day cannot be booked yet.",
    ("target_kg", "invalid"): "That goal weight is not a number.",
}


def _problem(request, problem) -> None:
    text = PROBLEMS.get((problem.field, problem.reason), "Please check what you typed.")
    messages.error(request, _(text))


def _day(text, *, default: date | None = None) -> date:
    try:
        return date.fromisoformat(text)
    except (TypeError, ValueError):
        return default or timezone.localdate()


def _time(text) -> time | None:
    try:
        return datetime.strptime(text, "%H:%M").time()
    except (TypeError, ValueError):
        return None


def _classes_on(member) -> bool:
    return module_services.is_enabled(member.gym, TRAINING_CLASSES)


# --- Book -----------------------------------------------------------------------


@require_GET
def book(request, token):
    """Everything a member can book, in one place, with what their package allows."""
    member = _member_for_token(token)
    classes_on = _classes_on(member)
    rows = []
    for place in places.places_for(member.gym):
        access = places.access_for(member, place)
        rows.append(
            {
                "place": place,
                "access": access,
                "in_now": places.people_in(place) if not place.is_booked else 0,
            }
        )
    massage_types = massage.types_for(member.gym) if classes_on else []
    # The tabs the gym actually offers, in the order the design shows them.
    tabs = []
    if classes_on:
        tabs += [("classes", _("Classes")), ("trainer", _("Trainers"))]
    if massage_types:
        tabs.append(("massage", _("Massage")))
    if rows:
        tabs.append(("places", _("Facilities")))
    keys = [key for key, _label in tabs]
    book_tab = (
        request.GET.get("tab") if request.GET.get("tab") in keys else (keys[0] if keys else "")
    )
    trainers = []
    if book_tab == "trainer":
        today = timezone.localdate()
        for trainer in classes.list_trainers(member.gym):
            free = classes.free_slots(trainer, today)[:1] if trainer.takes_personal_sessions else []
            trainers.append({"trainer": trainer, "next": free[0] if free else None})
    return _portal(
        request,
        "memberapp/book.html",
        member,
        "book",
        classes_on=classes_on,
        tabs=tabs,
        book_tab=book_tab,
        upcoming=services.upcoming_classes(member, limit=8) if book_tab == "classes" else [],
        today=timezone.localdate(),
        tomorrow=timezone.localdate() + timedelta(days=1),
        trainers=trainers,
        my_trainer_sessions=classes.personal_sessions_for(member)[:4] if classes_on else [],
        massage_types=massage_types,
        my_massages=massage.requests_of(member) if classes_on else [],
        place_rows=rows,
        many_branches=Branch.objects.for_gym(member.gym).filter(is_active=True).count() > 1,
        my_places=places.bookings_for(member),
    )


@require_http_methods(["GET", "POST"])
def place(request, token, public_id):
    """One place: its free times for a day, and a button to book or to say you are in."""
    member = _member_for_token(token)
    thing = get_object_or_404(
        Place.objects.for_gym(member.gym), public_id=public_id, is_active=True
    )
    if request.method == "POST":
        action = request.POST.get("action")
        try:
            if action == "in":
                places.check_in(member=member, place=thing)
                messages.success(request, _("Welcome in."))
            else:
                day, at = _day(request.POST.get("day")), _time(request.POST.get("at"))
                if at is None:
                    raise members.InvalidDetails("held_on", "invalid")
                places.book(member=member, place=thing, day=day, at=at)
                messages.success(request, _("Booked."))
        except places.NotAllowed as refused:
            messages.error(request, ACCESS_PROBLEMS.get(refused.reason, ACCESS_PROBLEMS[""]))
        except places.PlaceFull:
            messages.error(request, _("That time just filled up. Pick another."))
        except places.TooLate:
            messages.error(request, _("That time has gone."))
        except members.InvalidDetails as problem:
            _problem(request, problem)
        return redirect("memberapp:place", token=token, public_id=public_id)
    today = timezone.localdate()
    day = _day(request.GET.get("day"))
    if not today <= day <= today + timedelta(days=places.BOOK_AHEAD_DAYS):
        day = today
    return _portal(
        request,
        "memberapp/place.html",
        member,
        "book",
        place=thing,
        access=places.access_for(member, thing),
        day=day,
        days=[today + timedelta(days=n) for n in range(places.BOOK_AHEAD_DAYS + 1)],
        times=places.free_times(thing, day),
        mine=[b for b in places.bookings_for(member) if b.place_id == thing.pk],
        in_now=places.people_in(thing),
    )


@require_POST
def place_cancel(request, token, public_id):
    member = _member_for_token(token)
    booking = get_object_or_404(PlaceBooking.objects.for_gym(member.gym), public_id=public_id)
    try:
        places.cancel(member=member, booking=booking)
        messages.success(request, _("Cancelled."))
    except places.TooLate:
        messages.error(request, _("It is too close to the time to cancel. Please call reception."))
    except members.InvalidDetails:
        raise Http404 from None
    return redirect("memberapp:book", token=token)


@require_http_methods(["GET", "POST"])
def massage_request(request, token, public_id):
    """Ask for a massage: pick a day and a time, and the gym answers."""
    member = _member_for_token(token)
    if not _classes_on(member):
        raise Http404
    kind = get_object_or_404(MassageType.objects.for_gym(member.gym), public_id=public_id)
    branch = member.branch
    day = _day(request.POST.get("day") or request.GET.get("day"))
    slots = massage.free_slots(member.gym, branch=branch, massage_type=kind, day=day)
    if request.method == "POST":
        at = _time(request.POST.get("at"))
        chosen = next((s for s in slots if s.at == at), None)
        if chosen is None:
            messages.error(request, _("That time is no longer free. Pick another."))
        else:
            try:
                massage.request_as_member(
                    member=member,
                    massage_type=kind,
                    masseuse=chosen.masseuse,
                    branch=branch,
                    day=day,
                    at=at,
                )
            except members.InvalidDetails as problem:
                _problem(request, problem)
            else:
                messages.success(request, _("Asked. The gym will confirm your massage."))
                return redirect("memberapp:book", token=token)
    today = timezone.localdate()
    return _portal(
        request,
        "memberapp/massage.html",
        member,
        "book",
        kind=kind,
        day=day,
        days=[today + timedelta(days=n) for n in range(8)],
        slots=slots,
    )


# --- Train ----------------------------------------------------------------------


def _pool_length(member) -> int | None:
    pool = (
        places.places_for(member.gym, branch=member.branch)
        .filter(kind=PlaceKind.POOL, pool_length_m__isnull=False)
        .first()
    )
    return pool.pool_length_m if pool else None


@require_GET
def train(request, token):
    """Lift, swim, run: plans, today's session, and when the gym is quiet."""
    member = _member_for_token(token)
    today = timezone.localdate()
    kind = request.GET.get("kind", "lift")
    quiet_day = _day(request.GET.get("day"), default=today)
    hours = training.quiet_times(member.gym, day=quiet_day, branch=member.branch)
    top = max((n for _h, n in hours), default=0)
    slowest = sorted((n, h) for h, n in hours if 6 <= h <= 21)[:1]
    plans = list(training.plans_for(member))
    last_done = training.last_done_by_plan(member)
    for plan in plans:
        plan.last_done = last_done.get(plan.id)
    activities = training.activities_for(member, limit=8)
    for row in activities:
        row.pace = training.pace_text(row)
        row.how_long = training.duration_text(row.seconds)
        row.how_far = training.distance_text(row.distance_m)
    return _portal(
        request,
        "memberapp/train.html",
        member,
        "train",
        kind=kind,
        kinds=ActivityKind.choices,
        plans=plans,
        open_workout=WorkoutSession.objects.for_gym(member.gym)
        .filter(member=member, finished_at__isnull=True, started_at__date=today)
        .first(),
        recent_workouts=list(
            WorkoutSession.objects.for_gym(member.gym)
            .filter(member=member, finished_at__isnull=False)
            .select_related("plan")[:3]
        ),
        activities=activities,
        pool_length=_pool_length(member),
        hours=[{"hour": h, "n": n, "pct": round(100 * n / top) if top else 0} for h, n in hours],
        quiet_day=quiet_day,
        quiet_label=f"{slowest[0][1]:02d}:00" if slowest and top else "",
        busy_now=training.busy_now(member.gym, branch=member.branch),
        week=[today + timedelta(days=n) for n in range(7)],
    )


@require_POST
def workout_start(request, token):
    member = _member_for_token(token)
    plan = None
    if request.POST.get("plan"):
        plan = get_object_or_404(
            WorkoutPlan.objects.for_gym(member.gym), public_id=request.POST["plan"], member=member
        )
    try:
        workout = training.open_session(member, plan, title=_("Workout"))
    except members.InvalidDetails:
        raise Http404 from None
    return redirect("memberapp:workout", token=token, public_id=workout.public_id)


@require_http_methods(["GET", "POST"])
def workout(request, token, public_id):
    """Lifting: each exercise with last time's numbers, and a row for every set."""
    member = _member_for_token(token)
    session = get_object_or_404(
        WorkoutSession.objects.for_gym(member.gym), public_id=public_id, member=member
    )
    if request.method == "POST":
        data, action = request.POST, request.POST.get("action")
        try:
            if action == "set":
                logged = training.log_set(
                    member=member,
                    workout=session,
                    exercise=data.get("exercise"),
                    kg=data.get("kg", ""),
                    reps=data.get("reps"),
                )
                if logged.new_best:
                    messages.success(
                        request,
                        _("New best on %(name)s: %(kg)s kg.")
                        % {"name": logged.row.exercise, "kg": logged.row.kg.normalize()},
                    )
            elif action == "remove":
                row = get_object_or_404(session.sets.filter(member=member), pk=data.get("set"))
                training.remove_set(member=member, row=row)
            elif action == "finish":
                training.finish_session(member=member, workout=session)
                messages.success(request, _("Session saved. Well done."))
                return redirect("memberapp:train", token=token)
        except members.InvalidDetails as problem:
            _problem(request, problem)
        return redirect("memberapp:workout", token=token, public_id=public_id)

    done: dict[str, list] = {}
    for row in session.sets.all():
        done.setdefault(training.key_of(row.exercise), []).append(row)
    names: list[str] = []
    if session.plan_id:
        names = [e.name for e in session.plan.exercises.all()]
    for row in session.sets.all():
        if training.key_of(row.exercise) not in [training.key_of(n) for n in names]:
            names.append(row.exercise)
    planned = (
        {training.key_of(e.name): e for e in session.plan.exercises.all()}
        if session.plan_id
        else {}
    )
    blocks = []
    for name in names:
        key = training.key_of(name)
        last = training.last_time(member, name, before=session)
        sets = done.get(key, [])
        plan_row = planned.get(key)
        suggest_kg = (
            sets[-1].kg if sets else (last.kg if last else (plan_row.kg if plan_row else ""))
        )
        suggest_reps = (
            sets[-1].reps if sets else (last.reps if last else (plan_row.reps if plan_row else ""))
        )
        blocks.append(
            {
                "name": name,
                "last": last,
                "sets": sets,
                "plan": plan_row,
                "kg": suggest_kg.normalize() if isinstance(suggest_kg, Decimal) else suggest_kg,
                "reps": suggest_reps,
            }
        )
    return _portal(
        request,
        "memberapp/workout.html",
        member,
        "train",
        session=session,
        blocks=blocks,
        names=training.exercise_names(member),
    )


@require_POST
def activity(request, token):
    member = _member_for_token(token)
    data = request.POST
    try:
        result = training.log_activity(
            member=member,
            kind=data.get("kind", ""),
            time_text=data.get("time", ""),
            distance_m=data.get("distance") or None,
            laps=data.get("laps") or None,
            lap_length_m=data.get("lap_length") or None,
            done_on=_day(data.get("on")) if data.get("on") else None,
            note=data.get("note", ""),
        )
    except members.InvalidDetails as problem:
        _problem(request, problem)
        return redirect(f"{reverse('memberapp:train', args=[token])}?kind={data.get('kind', '')}")
    row = result.row
    text = _("Saved: %(far)s in %(time)s.") % {
        "far": training.distance_text(row.distance_m) or row.get_kind_display(),
        "time": training.duration_text(row.seconds),
    }
    if result.new_best:
        text += " " + result.new_best + "."
    messages.success(request, text)
    return redirect("memberapp:train", token=token)


@require_http_methods(["GET", "POST"])
def plan_edit(request, token, public_id=None):
    """Write or change a plan: a list of exercises with sets, times and weight."""
    member = _member_for_token(token)
    plan = None
    if public_id:
        plan = get_object_or_404(
            WorkoutPlan.objects.for_gym(member.gym),
            public_id=public_id,
            member=member,
            is_active=True,
        )
    if request.method == "POST":
        if request.POST.get("action") == "delete" and plan:
            training.archive_plan(member=member, plan=plan)
            messages.success(request, _("Plan removed."))
            return redirect("memberapp:train", token=token)
        try:
            training.save_plan(
                member=member,
                name=request.POST.get("name", ""),
                exercises=_rows(request.POST),
                plan=plan,
            )
        except members.InvalidDetails as problem:
            _problem(request, problem)
        else:
            messages.success(request, _("Plan saved."))
            return redirect("memberapp:train", token=token)
    return _portal(
        request,
        "memberapp/plan_edit.html",
        member,
        "train",
        plan=plan,
        rows=_form_rows(plan),
        names=training.exercise_names(member),
    )


def _rows(data) -> list[dict]:
    return [
        {
            "name": name,
            "sets": data.getlist("sets")[i] if i < len(data.getlist("sets")) else "3",
            "reps": data.getlist("reps")[i] if i < len(data.getlist("reps")) else "10",
            "kg": data.getlist("kg")[i] if i < len(data.getlist("kg")) else "",
        }
        for i, name in enumerate(data.getlist("name_row"))
    ]


def _form_rows(plan) -> list[dict]:
    rows = (
        [
            {"name": e.name, "sets": e.sets, "reps": e.reps, "kg": e.kg.normalize() if e.kg else ""}
            for e in plan.exercises.all()
        ]
        if plan
        else []
    )
    rows += [{"name": "", "sets": 3, "reps": 10, "kg": ""} for _n in range(max(3, 6 - len(rows)))]
    return rows


@require_GET
def calendar_reminder(request, token):
    """A calendar entry the phone can add, so it reminds the member to train."""
    _member_for_token(token)
    day = _day(request.GET.get("day"))
    at = _time(request.GET.get("at")) or time(18, 0)
    title = (request.GET.get("title") or "Training")[:60].replace("\n", " ")
    start = datetime.combine(day, at)
    end = start + timedelta(hours=1)
    stamp = "%Y%m%dT%H%M%S"
    text = "\r\n".join(
        [
            "BEGIN:VCALENDAR",
            "VERSION:2.0",
            "PRODID:-//Gym Business OS//EN",
            "BEGIN:VEVENT",
            f"UID:{start.strftime(stamp)}-{abs(hash(title))}@gymos",
            f"DTSTAMP:{timezone.now().strftime('%Y%m%dT%H%M%SZ')}",
            f"DTSTART:{start.strftime(stamp)}",
            f"DTEND:{end.strftime(stamp)}",
            f"SUMMARY:{title}",
            "BEGIN:VALARM",
            "TRIGGER:-PT30M",
            "ACTION:DISPLAY",
            f"DESCRIPTION:{title}",
            "END:VALARM",
            "END:VEVENT",
            "END:VCALENDAR",
            "",
        ]
    )
    response = HttpResponse(text, content_type="text/calendar; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="training.ics"'
    response["Cache-Control"] = "no-store"
    return response


# --- Progress -------------------------------------------------------------------


@require_http_methods(["GET", "POST"])
def progress(request, token):
    """Weight, streak, visits and lifts: how the member is getting on."""
    member = _member_for_token(token)
    if request.method == "POST":
        data, action = request.POST, request.POST.get("action")
        try:
            if action == "weight":
                training.log_weight(
                    member=member,
                    kg=data.get("kg", ""),
                    source="photo" if data.get("from_photo") == "1" else "typed",
                )
                messages.success(request, _("Weight saved."))
            elif action == "goal":
                training.set_goal(member=member, target_kg=data.get("target_kg", ""))
                messages.success(request, _("Goal saved."))
        except members.InvalidDetails as problem:
            _problem(request, problem)
        return redirect("memberapp:progress", token=token)
    today = timezone.localdate()
    streak = attendance.streak_of(member, today)
    member_portal.earn_streak_reward(member=member, streak=streak)
    rules = member_portal.settings_for(member.gym)
    view = training.weight_view(member)
    since = today - timedelta(days=60)
    return _portal(
        request,
        "memberapp/progress.html",
        member,
        "progress",
        weight=view,
        streak=streak,
        visits_month=training.visits_in_month(member, today=today),
        visits_total=attendance.visits_for(member).count(),
        together=training.trained_together(member, since=since),
        lifts=training.lifts_summary(member, today)[:6],
        totals=training.activity_totals(member, today - timedelta(days=30)),
        reward_goal=(rules.streak_reward_percent, rules.streak_reward_weeks),
        last_weight_text=str(view.latest.kg) if view.latest else "",
    )


@require_http_methods(["GET", "POST"])
def lift_history(request, token, name):
    member = _member_for_token(token)
    history = training.exercise_history(member, name)
    if not history:
        raise Http404
    values = [float(kg) for _d, kg in history]
    low, high = min(values) - 1, max(values) + 1
    steps = max(1, len(values) - 1)
    spread = high - low
    pts = " ".join(
        f"{round(6 + 288 * i / steps, 1)},{round(6 + 78 * (1 - (v - low) / spread), 1)}"
        for i, v in enumerate(values)
    )
    return _portal(
        request,
        "memberapp/lift.html",
        member,
        "progress",
        name=name,
        history=history,
        points=pts,
        best=max(values),
    )


# --- Offers ---------------------------------------------------------------------


@require_GET
def offers(request, token):
    """What the gym has for the member: rewards earned, deals, events, a welcome back."""
    member = _member_for_token(token)
    today = timezone.localdate()
    rules = member_portal.settings_for(member.gym)
    last = attendance.visits_for(member).first()
    away_days = (today - last.checked_in_on).days if last else None
    birthday = None
    if member.date_of_birth:
        mark = (
            member.date_of_birth.replace(year=today.year)
            if not (member.date_of_birth.month == 2 and member.date_of_birth.day == 29)
            else date(today.year, 2, 28)
        )
        if abs((mark - today).days) <= 3:
            birthday = mark
    status = attendance.assess(member)
    return _portal(
        request,
        "memberapp/offers.html",
        member,
        "offers",
        promotions=services.promotions_for_member(member, today),
        sells_memberships=bool(services.renewal_choices(member)),
        rewards=list(member_portal.unused_rewards(member)),
        announcements=list(member_portal.announcements(member.gym, limit=6)),
        friend_percent=rules.friend_percent,
        referral_percent=rules.referral_percent,
        deals=member_portal.deals_for_member(member),
        deals_exist=bool(member_portal.deals_for_owner(member.gym)),
        welcome_back=away_days is not None and away_days >= 14 and status.allowed,
        away_days=away_days,
        birthday=birthday,
        new_month=today.day <= 3,
    )


# --- For the gym ----------------------------------------------------------------

PLACE_ERRORS = {
    ("name", "required"): "Give the place a name.",
    ("name", "taken"): "You already have a place with that name at this branch.",
    ("units", "out_of_range"): "Lanes or courts: between 1 and 30. People at once: up to 100.",
    ("slot_minutes", "out_of_range"): "A booking lasts between 10 minutes and 4 hours.",
    ("closes_at", "before_opening"): "Closing time must be after opening time.",
    ("pool_length_m", "out_of_range"): "A pool lap is between 10 and 100 metres.",
}


def _time_field(text, fallback: time) -> time:
    return _time(text) or fallback


@gym_required(*MANAGER_ROLES)
def places_admin(request):
    """The gym's places: add one, change one, hide one."""
    editing = None
    if request.GET.get("edit"):
        editing = get_object_or_404(
            Place.objects.for_gym(request.gym), public_id=request.GET["edit"]
        )
    if request.method == "POST":
        data = request.POST
        try:
            if data.get("action") == "hide":
                thing = get_object_or_404(
                    Place.objects.for_gym(request.gym), public_id=data.get("place")
                )
                places.set_place_active(
                    by=request.assignment, place=thing, active=not thing.is_active
                )
            else:
                branch = get_object_or_404(
                    Branch.objects.for_gym(request.gym), public_id=data.get("branch")
                )
                service = (
                    get_object_or_404(
                        Service.objects.for_gym(request.gym), public_id=data["service"]
                    )
                    if data.get("service")
                    else None
                )
                places.save_place(
                    by=request.assignment,
                    place=editing,
                    branch=branch,
                    name=data.get("name", ""),
                    kind=data.get("kind", PlaceKind.OTHER),
                    use=data.get("use", PlaceUse.OPEN),
                    slot_minutes=data.get("slot_minutes") or 60,
                    units=data.get("units") or 1,
                    people_per_unit=data.get("people_per_unit") or 1,
                    opens_at=_time_field(data.get("opens_at"), time(6, 0)),
                    closes_at=_time_field(data.get("closes_at"), time(21, 0)),
                    pool_length_m=data.get("pool_length_m") or None,
                    service=service,
                )
        except members.InvalidDetails as problem:
            messages.error(
                request,
                _(PLACE_ERRORS.get((problem.field, problem.reason), "Please check the form.")),
            )
        else:
            messages.success(request, _("Saved."))
            return redirect("memberapp:places_admin")
    return render(
        request,
        "memberapp/places_admin.html",
        {
            "places": places.places_for(request.gym, active_only=False),
            "branches": Branch.objects.for_gym(request.gym).filter(is_active=True),
            "services": Service.objects.for_gym(request.gym).filter(is_active=True),
            "kinds": PlaceKind.choices,
            "uses": PlaceUse.choices,
            "editing": editing,
        },
    )


@gym_required(*CHECK_IN_ROLES)
def member_plans(request, public_id):
    """A trainer writes a plan for a member, or changes one."""
    member = _staff_member(request, public_id)
    plan = None
    if request.GET.get("plan"):
        plan = get_object_or_404(
            WorkoutPlan.objects.for_gym(request.gym),
            public_id=request.GET["plan"],
            member=member,
            is_active=True,
        )
    if request.method == "POST":
        try:
            training.save_plan(
                member=member,
                name=request.POST.get("name", ""),
                exercises=_rows(request.POST),
                plan=plan,
                by=request.assignment,
            )
        except members.InvalidDetails as problem:
            _problem(request, problem)
        else:
            messages.success(
                request,
                _("Plan saved. %(name)s will see it under Train.") % {"name": member.full_name},
            )
            return redirect("memberapp:member_plans", public_id=public_id)
    return render(
        request,
        "memberapp/member_plans.html",
        {
            "member": member,
            "plans": training.plans_for(member),
            "plan": plan,
            "rows": _form_rows(plan),
        },
    )


# --- The exercise library (question 40) -------------------------------------------


@require_GET
def exercises(request, token):
    """The exercise library, by muscle group, with how to do each one."""
    member = _member_for_token(token)
    group = request.GET.get("group", "")
    return _portal(
        request,
        "memberapp/exercises.html",
        member,
        "train",
        groups=training.library_groups(),
        group=group,
        items=training.library(group),
    )


@require_GET
def exercise_picture(request, public_id):
    """An exercise's picture. Not personal data: the same for everybody."""
    found = Exercise.objects.filter(public_id=public_id, is_active=True).only("picture").first()
    if found is None or not found.picture:
        raise Http404("No picture.")
    response = HttpResponse(bytes(found.picture), content_type="image/jpeg")
    response["Cache-Control"] = "public, max-age=86400"
    return response


@require_GET
def exercise_video(request, public_id):
    """An exercise's short clip (decision 0066). Not personal data: the same for everybody."""
    found = Exercise.objects.filter(public_id=public_id, is_active=True).first()
    path = training.video_path(found) if found is not None else None
    if path is None:
        raise Http404("No video.")
    response = FileResponse(path.open("rb"), content_type="video/mp4")
    response["Cache-Control"] = "public, max-age=86400"
    return response
