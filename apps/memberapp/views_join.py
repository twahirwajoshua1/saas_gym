"""
The gym's public page, for the things that need a time or a place: a massage or
a class (decision 0045). Nobody is signed in. They pick the time or the place,
give a name and phone, and reception finishes it when they pay. The time or
place is held for them from the moment they ask.
"""

from datetime import date, datetime, timedelta

from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods

from apps.classes import services as classes
from apps.core import tenant_db
from apps.gyms.models import Branch, Gym
from apps.massage import services as massage
from apps.massage.models import MassageType
from apps.memberapp.forms import PhoneBookingForm
from apps.memberapp.views import _member_from_cookie
from apps.members import portal as member_portal
from apps.members import services as members
from apps.members import views as join_views
from apps.members.models import Service
from apps.modules import services as module_services
from apps.modules.catalog import TRAINING_CLASSES


def _gym(public_id) -> Gym:
    """The gym behind the link: the database is told which gym this page is for."""
    gym = get_object_or_404(Gym, public_id=public_id, is_active=True)
    tenant_db.set_current_gym(gym.pk)
    if not module_services.is_enabled(gym, TRAINING_CLASSES):
        raise Http404("Classes and massages are not switched on here.")
    return gym


def _day(text) -> date:
    try:
        return date.fromisoformat(text)
    except (TypeError, ValueError):
        return timezone.localdate()


def _time(text):
    try:
        return datetime.strptime(text, "%H:%M").time()
    except (TypeError, ValueError):
        return None


def _known(request, gym):
    """The member this phone belongs to at this gym, if it is their own phone."""
    if request.GET.get("not_me"):
        return None
    member = _member_from_cookie(request)
    return member if member is not None and member.gym_id == gym.pk else None


def _filled(request, known):
    """The posted form, with the details of a recognised member filled in as theirs."""
    if known is None or request.method != "POST":
        return request.POST or None
    posted = request.POST.copy()
    posted["full_name"] = known.full_name
    posted["phone"] = known.person.phone
    if known.date_of_birth:
        posted["dob_day"] = known.date_of_birth.day
        posted["dob_month"] = known.date_of_birth.month
        posted["dob_year"] = known.date_of_birth.year
        posted["parent_consent"] = "on" if known.parent_consent else ""
    return posted


def _page(request, gym, form, **extra):
    known = _known(request, gym)
    context = {
        "gym": gym,
        "known": known,
        "birth_known": bool(known and known.date_of_birth),
        "greeting": members.greeting_for(known) if known else None,
        "form": form,
        "brand": member_portal.brand_for(gym),
        "rules": member_portal.settings_for(gym),
        **extra,
    }
    return render(request, "memberapp/join_booking.html", context)


def _done(gym, signup):
    return redirect("members:joined", gym_id=gym.public_id, public_id=signup.public_id)


def _problem(form, problem) -> None:
    text = {
        ("starts_at", "taken"): _("That time was just taken. Please pick another."),
        ("held_on", "out_of_range"): _("Pick a day in the next few days."),
        ("phone", "invalid"): _("That phone number does not look right."),
        ("service", "not_offered"): _("This is not for sale right now."),
        ("gym", "too_many_signups"): _("Too many people signed up just now. Try again soon."),
    }.get((problem.field, problem.reason), _("Please check what you typed."))
    form.add_error(problem.field if problem.field in form.fields else None, text)


@require_http_methods(["GET", "POST"])
def join_massage(request, gym_id, type_id):
    """Pick a massage time, give a name and phone, and the time is held for you."""
    gym = _gym(gym_id)
    kind = get_object_or_404(
        MassageType.objects.for_gym(gym).filter(is_active=True), public_id=type_id
    )
    branches = [
        b
        for b in Branch.objects.for_gym(gym).filter(is_active=True)
        if massage.masseuses_for(gym, b)
    ]
    asked = request.GET.get("branch") or request.POST.get("branch")
    branch = next((b for b in branches if str(b.public_id) == asked), None) or (
        branches[0] if branches else None
    )
    asked_day = request.POST.get("day") or request.GET.get("day")
    day = _day(asked_day)
    slots = massage.free_slots(gym, branch=branch, massage_type=kind, day=day) if branch else []
    if not asked_day and branch and not slots:
        # Nothing left today: open on the first day that has a free time.
        for ahead in range(1, 8):
            later = timezone.localdate() + timedelta(days=ahead)
            found = massage.free_slots(gym, branch=branch, massage_type=kind, day=later)
            if found:
                day, slots = later, found
                break
    form = PhoneBookingForm(
        _filled(request, _known(request, gym)),
        pay_methods=join_views._pay_methods(member_portal.settings_for(gym)),
    )
    if request.method == "POST" and form.is_valid():
        at = _time(request.POST.get("at"))
        if at is None:
            form.add_error(None, _("Pick a time."))
        else:
            try:
                signup = massage.sign_up_for(
                    gym,
                    massage_type=kind,
                    branch=branch,
                    day=day,
                    at=at,
                    full_name=form.cleaned_data["full_name"],
                    phone=form.cleaned_data["phone"],
                    pay_method=form.cleaned_data["pay_method"],
                    date_of_birth=form.cleaned_data["date_of_birth"],
                    parent_consent=form.cleaned_data["parent_consent"],
                )
            except members.AlreadySignedUp as waiting:
                return _done(gym, waiting.signup)
            except members.InvalidDetails as problem:
                _problem(form, problem)
            else:
                return _done(gym, signup)
    today = timezone.localdate()
    return _page(
        request,
        gym,
        form,
        kind=kind,
        what="massage",
        title=kind.name,
        subtitle=_("%(m)s minutes · %(p)s RWF") % {"m": kind.minutes, "p": f"{kind.price_rwf:,}"},
        day=day,
        days=[today + timedelta(days=n) for n in range(8)],
        slots=slots,
        branch=branch,
        branches=branches if len(branches) > 1 else [],
        picked=request.POST.get("at", ""),
    )


@require_http_methods(["GET", "POST"])
def join_class(request, gym_id, service_id):
    """Pick a class session, give a name and phone, and the place is held for you."""
    gym = _gym(gym_id)
    service = get_object_or_404(
        Service.objects.for_gym(gym).filter(is_active=True), public_id=service_id
    )
    today = timezone.localdate()
    held = classes.held_counts(gym)
    rows = []
    for s in classes.timetable(gym, today, days=7):
        if s.class_type.service_id != service.pk or s.is_cancelled or not s.class_type.is_active:
            continue
        left = max(0, s.places - s.taken - held.get(s.public_id, 0))
        closed = classes.starts(s) <= timezone.now() + timedelta(minutes=classes.CLOSES_MINUTES)
        if not closed:
            rows.append({"session": s, "left": left})
    form = PhoneBookingForm(
        _filled(request, _known(request, gym)),
        pay_methods=join_views._pay_methods(member_portal.settings_for(gym)),
    )
    if request.method == "POST" and form.is_valid():
        chosen = next(
            (
                r["session"]
                for r in rows
                if str(r["session"].public_id) == request.POST.get("session")
            ),
            None,
        )
        if chosen is None:
            form.add_error(None, _("Pick a class."))
        else:
            try:
                signup = classes.sign_up_for(
                    gym,
                    session=chosen,
                    full_name=form.cleaned_data["full_name"],
                    phone=form.cleaned_data["phone"],
                    pay_method=form.cleaned_data["pay_method"],
                    date_of_birth=form.cleaned_data["date_of_birth"],
                    parent_consent=form.cleaned_data["parent_consent"],
                )
            except members.AlreadySignedUp as waiting:
                return _done(gym, waiting.signup)
            except classes.ClassFull:
                form.add_error(None, _("Sorry, that class is full. Pick another."))
            except classes.TooLate:
                form.add_error(None, _("Booking for that class has closed."))
            except members.InvalidDetails as problem:
                _problem(form, problem)
            else:
                return _done(gym, signup)
    return _page(
        request,
        gym,
        form,
        what="class",
        title=service.name,
        subtitle=_("%(p)s RWF a place") % {"p": f"{service.price_rwf:,}"},
        rows=rows,
        picked=request.POST.get("session", ""),
    )
