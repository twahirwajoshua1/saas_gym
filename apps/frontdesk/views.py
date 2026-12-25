"""
Screens: the receptionist's Desk, connecting entrance tablets, and the
tablet itself (which has no sign-in: it is identified by a secret cookie).
"""

import json
import uuid
from datetime import timedelta

import segno
from django.contrib import messages
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_time
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from apps.attendance import services as attendance
from apps.billing import services as billing
from apps.billing.forms import PayNow, SignUpPaymentForm
from apps.billing.models import PaymentMethod, ShiftClose
from apps.core.amounts import parse_rwf
from apps.corporate import services as corporate
from apps.corporate.models import Employee
from apps.frontdesk import services
from apps.frontdesk.forms import DoorSaleForm
from apps.frontdesk.models import EntranceTablet, ScanProblem
from apps.gyms import services as gym_services
from apps.gyms import session
from apps.gyms.models import Branch
from apps.gyms.permissions import CHECK_IN_ROLES, FRONT_DESK_ROLES, MANAGER_ROLES
from apps.gyms.tenancy import gym_required
from apps.massage import services as massage
from apps.massage.models import MassageType
from apps.members import portal as member_portal
from apps.members import services as member_services
from apps.members.models import Member, SignUp, SignUpKind, SignUpStatus
from apps.modules import plans as module_plans
from apps.modules import services as module_services
from apps.modules.catalog import (
    ATTENDANCE_ACCESS,
    CORPORATE_WELLNESS,
    PAYMENTS_FINANCE,
    TRAINING_CLASSES,
)
from apps.modules.decorators import module_required, plan_page
from apps.sales import services as sales

COOKIE = "gymos_tablet"
COOKIE_AGE = 3 * 365 * 24 * 3600


def _desk_branch(request) -> Branch | None:
    return session.desk_branch(request)


# --- The Desk ---------------------------------------------------------------------


@gym_required(*CHECK_IN_ROLES)
def desk(request):
    if request.assignment.role in MANAGER_ROLES and not gym_services.managers_work_desk(
        request.gym
    ):
        # The receptionist runs the desk; the owner is shown the business.
        return redirect("gyms:home")
    if not module_services.is_enabled(request.gym, ATTENDANCE_ACCESS):
        # Without check-in switched on, the desk's daily work is the member list.
        return redirect("frontdesk:people")
    today = timezone.localdate()
    branch = _desk_branch(request)
    shift = None
    if request.assignment.role in FRONT_DESK_ROLES and module_services.is_enabled(
        request.gym, PAYMENTS_FINANCE
    ):
        shift = billing.shift_summary(request.gym, request.user.person)
    context = {
        "today": today,
        "branch": branch,
        "payments_on": module_services.is_enabled(request.gym, PAYMENTS_FINANCE),
        "branches": Branch.objects.for_gym(request.gym).filter(is_active=True),
        "counts": services.counts_today(request.gym, today, branch),
        "problems": services.open_problems(request.gym, branch),
        "member_requests": member_portal.open_requests(request.gym),
        "arrivals": services.arrivals(request.gym, today, branch),
        "shift": shift,
        "tablets": services.tablets_for(request.gym).filter(
            **({"branch": branch} if branch else {})
        ),
        "corporate_on": module_services.is_enabled(request.gym, CORPORATE_WELLNESS),
        "offline_cash": list(services.offline_cash_to_record(request.gym)),
        "lead_reminders": sales.to_reach(request.gym, today),
        "reminders": services.reminders(request.gym, today)
        # A staff tool: it rests while the gym's plan is unpaid (0061).
        if not module_plans.staff_tools_resting(request.gym)
        else [],
        "signups": member_services.waiting_signups(request.gym)
        if module_services.is_enabled(request.gym, PAYMENTS_FINANCE)
        else [],
        "starting_soon": services.starting_soon(request.gym),
        "massage_requests": massage.waiting_for_the_gym(request.gym, branch)
        if module_services.is_enabled(request.gym, TRAINING_CLASSES)
        else [],
    }
    context["needs_you"] = services.needs_you_count(
        problems=context["problems"],
        signups=context["signups"],
        massage_requests=context["massage_requests"],
        member_requests=context["member_requests"],
    )
    context["ending_soon"] = services.ending_soon_count(request.gym, today)
    if request.headers.get("HX-Request"):
        return render(request, "frontdesk/_desk_live.html", context)
    return render(request, "frontdesk/desk.html", context)


@gym_required(*CHECK_IN_ROLES)
def desk_search(request):
    """
    The desk's one search: members and company staff in one list.

    Someone who is both (their own membership, and their employer's contract)
    comes up twice, under a note asking which one they are using today: the
    person decides, and the receptionist taps that one.
    """
    query = request.GET.get("q", "")
    members = attendance.find_for_check_in(request.gym, query)
    lookups = []
    if module_services.is_enabled(request.gym, CORPORATE_WELLNESS):
        branch = _desk_branch(request)
        lookups = corporate.find_for_desk(request.gym, query)
        for lookup in lookups:
            lookup.covered = corporate.covered_at_desk(lookup, branch)
    member_people = {result.member.person_id: result.member.full_name for result in members}
    both = [
        {"name": member_people[lookup.employee.person_id], "company": lookup.employee.company.name}
        for lookup in lookups
        if lookup.employee.person_id in member_people
    ]
    match = corporate.CARD_LINK.search(query)
    return render(
        request,
        "frontdesk/_desk_search.html",
        {
            "query": query,
            "results": members,
            "lookups": lookups,
            "both": both,
            "searched": len(query.strip()) >= attendance.MIN_SEARCH_LENGTH,
            "next": reverse("frontdesk:desk"),
            "code": match.group(2) if match and match.group(2) else "",
        },
    )


@gym_required(*CHECK_IN_ROLES)
@require_POST
def problem_done(request, public_id):
    problem = get_object_or_404(ScanProblem.objects.for_gym(request.gym), public_id=public_id)
    services.resolve(by=request.assignment, problem=problem)
    return redirect("frontdesk:desk")


# --- Connecting tablets ------------------------------------------------------------


@gym_required(*MANAGER_ROLES)
@module_required(ATTENDANCE_ACCESS)
def tablets(request):
    branches = Branch.objects.for_gym(request.gym).filter(is_active=True)
    if request.method == "POST":
        branch = get_object_or_404(branches, public_id=request.POST.get("branch") or None)
        tablet = services.add_tablet(
            by=request.assignment, branch=branch, name=request.POST.get("name", "")
        )
        messages.success(
            request,
            _("Tablet added. On the tablet, open %(url)s and type the code %(code)s.")
            % {"url": request.build_absolute_uri("/tablet/"), "code": tablet.pairing_code},
        )
        return redirect("frontdesk:tablets")
    return render(
        request,
        "frontdesk/tablets.html",
        {
            "tablets": services.tablets_for(request.gym),
            "branches": branches,
            "tablet_url": request.build_absolute_uri("/tablet/"),
            "now": timezone.now(),
        },
    )


@gym_required(*MANAGER_ROLES)
@require_POST
def tablet_action(request, public_id):
    tablet = get_object_or_404(EntranceTablet.objects.for_gym(request.gym), public_id=public_id)
    if request.POST.get("action") == "disconnect":
        services.disconnect(by=request.assignment, tablet=tablet)
        messages.success(request, _("%(name)s was disconnected.") % {"name": tablet.name})
    else:
        services.new_code(by=request.assignment, tablet=tablet)
        messages.success(
            request,
            _("New code for %(name)s: %(code)s")
            % {"name": tablet.name, "code": tablet.pairing_code},
        )
    return redirect("frontdesk:tablets")


# --- The tablet itself (no sign-in) --------------------------------------------------


def _tablet(request):
    return services.tablet_for(request.COOKIES.get(COOKIE))


def _kiosk_context(tablet):
    today = timezone.localdate()
    league = []
    if module_services.is_enabled(tablet.gym, CORPORATE_WELLNESS):
        league = corporate.league(today)[:5]
    return {"tablet": tablet, "league": league}


def kiosk(request):
    tablet = _tablet(request)
    if tablet is None:
        return render(request, "frontdesk/kiosk_connect.html", {"error": ""})
    response = render(request, "frontdesk/kiosk.html", _kiosk_context(tablet))
    response["Cache-Control"] = "no-store"
    return response


def kiosk_code(request):
    """
    The changing code members scan with their own phone. Shown on a tablet that
    is already connected to the gym. Refreshes itself every few seconds.
    """
    tablet = _tablet(request)
    if tablet is None:
        return _gone()
    rules = member_portal.settings_for(tablet.gym)
    on = rules.tablet_scan_on
    link = ""
    if on:
        code = attendance.door_code(tablet.branch)
        link = request.build_absolute_uri(
            reverse("memberapp:scan", args=[tablet.branch.public_id, code])
        )
    response = render(
        request,
        "frontdesk/kiosk_code.html",
        {"tablet": tablet, "on": on, "qr": segno_svg(link) if link else ""},
    )
    response["Cache-Control"] = "no-store"
    return response


@require_POST
def kiosk_connect(request):
    result = services.connect(request.POST.get("code", ""))
    if result is None:
        if services.pairing_paused():
            error = _("Too many wrong codes. Connecting tablets is paused for 15 minutes.")
        else:
            error = _("That code is not right or has expired. Ask the gym owner for a new one.")
        return render(request, "frontdesk/kiosk_connect.html", {"error": error})
    tablet, secret = result
    response = redirect("frontdesk:kiosk")
    response.set_cookie(
        COOKIE,
        secret,
        max_age=COOKIE_AGE,
        httponly=True,
        samesite="Lax",
        secure=request.is_secure(),
    )
    return response


def _outcome(request, tablet, outcome):
    return render(request, "frontdesk/_kiosk_outcome.html", {"o": outcome, "tablet": tablet})


def _gone():
    response = HttpResponse("", status=403)
    response["HX-Redirect"] = "/tablet/"
    return response


@require_POST
def kiosk_scan(request):
    tablet = _tablet(request)
    if tablet is None:
        return _gone()
    return _outcome(request, tablet, services.scan(tablet, request.POST.get("text", "")))


@require_POST
def kiosk_member_enter(request, public_id):
    """A member ticked on the tablet what they are doing today."""
    tablet = _tablet(request)
    if tablet is None:
        return _gone()
    member = get_object_or_404(
        Member.objects.for_gym(tablet.gym).select_related("person"), public_id=public_id
    )
    outcome = services.member_enter(tablet, member, request.POST.getlist("service"))
    return _outcome(request, tablet, outcome)


@require_POST
def kiosk_enter(request, public_id):
    tablet = _tablet(request)
    if tablet is None:
        return _gone()
    employee = get_object_or_404(
        Employee.objects.select_related("person", "company"), public_id=public_id
    )
    chosen = []
    for value in request.POST.getlist("service"):
        try:
            chosen.append(uuid.UUID(value))
        except ValueError:
            continue
    outcome = services.employee_enter(
        tablet,
        employee,
        chosen,
        code=request.POST.get("code", ""),
        pin=request.POST.get("pin", ""),
    )
    return _outcome(request, tablet, outcome)


def kiosk_pin(request):
    tablet = _tablet(request)
    if tablet is None:
        return _gone()
    if request.method == "POST":
        outcome = services.pin_entry(
            tablet, request.POST.get("phone", ""), request.POST.get("pin", "")
        )
        if outcome.kind == "choose":
            outcome.code = ""
            return render(
                request,
                "frontdesk/_kiosk_outcome.html",
                {"o": outcome, "tablet": tablet, "pin": request.POST.get("pin", "")},
            )
        return _outcome(request, tablet, outcome)
    return render(request, "frontdesk/_kiosk_pin.html", {"tablet": tablet})


def kiosk_idle(request):
    return HttpResponse("")


# --- Everyone the desk deals with -------------------------------------------


@gym_required(*FRONT_DESK_ROLES)
def people(request):
    """
    The Members page: the gym's own members and the staff of its companies,
    in one list, because at the desk they are both just somebody at the door.
    """
    query = request.GET.get("q", "")
    state = request.GET.get("show", "")
    group = request.GET.get("company", services.EVERYONE)
    companies = (
        corporate.companies_with_contracts(request.gym)
        if module_services.is_enabled(request.gym, CORPORATE_WELLNESS)
        else []
    )
    page, rows = services.people_page(
        request.gym,
        query=query,
        state=state,
        group=group if companies else services.INDIVIDUALS,
        page_number=request.GET.get("page"),
    )
    context = {
        "page": page,
        "rows": rows,
        "query": query,
        "state": state if state in member_services.MEMBER_STATES else "",
        "group": group,
        "companies": companies,
        "today": timezone.localdate(),
    }
    # When the search box asks (via HTMX), send back only the results part.
    if request.headers.get("HX-Request"):
        return render(request, "frontdesk/_people_results.html", context)
    return render(request, "frontdesk/people_list.html", context)


# --- Sign-ups waiting for payment -------------------------------------------


def _signup(request, public_id) -> SignUp:
    return get_object_or_404(
        SignUp.objects.for_gym(request.gym).select_related("package"), public_id=public_id
    )


@gym_required(*FRONT_DESK_ROLES)
@module_required(PAYMENTS_FINANCE)
def signup_accept(request, public_id):
    """
    Somebody signed up on their phone and has come to the desk to pay.

    One step does all of it: the member is registered, the package is sold and
    the money is recorded, so nothing is half done if the receptionist is
    called away.
    """
    signup = _signup(request, public_id)
    form = SignUpPaymentForm(request.POST or None)
    if signup.status != SignUpStatus.WAITING:
        messages.error(request, _("This sign-up has already been handled."))
        return redirect("frontdesk:desk")

    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            done = services.accept_signup(
                by=request.assignment,
                signup=signup,
                branch=_desk_branch(request),
                method=data["method"],
                amount_rwf=None if data["pay_now"] == PayNow.FULL else data["amount_rwf"],
                idempotency_key=data["idempotency_key"],
                package_ref=request.POST.get("package") or None,
            )
        except member_services.AlreadyMember:
            messages.error(request, _("This phone is already a member here."))
            return redirect("frontdesk:desk")
        except member_services.InvalidDetails as problem:
            form.add_error(None, _("Check this value: %(field)s") % {"field": problem.field})
        else:
            messages.success(
                request,
                _("%(name)s paid for %(what)s.")
                % {"name": done.member.full_name, "what": done.label},
            )
            if done.payment is not None:
                return redirect("billing:receipt", public_id=done.payment.public_id)
            return redirect("members:member_detail", public_id=done.member.public_id)

    undecided = signup.kind == SignUpKind.PACKAGE and signup.package_id is None
    return render(
        request,
        "frontdesk/signup_accept.html",
        {
            "signup": signup,
            "form": form,
            "choices": member_services.packages_on_sale(request.gym) if undecided else None,
        },
    )


@gym_required(*FRONT_DESK_ROLES)
@require_POST
def signup_drop(request, public_id):
    member_services.drop_signup(by=request.assignment, signup=_signup(request, public_id))
    messages.success(request, _("Taken off the list."))
    return redirect("frontdesk:desk")


# --- Selling at the door -------------------------------------------------------


def _door_form(request, data=None):
    return DoorSaleForm(
        data,
        services=services.door_services(request.gym),
        massage_types=(
            massage.types_for(request.gym)
            if module_services.is_enabled(request.gym, TRAINING_CLASSES)
            else None
        ),
    )


@gym_required(*FRONT_DESK_ROLES)
@module_required(PAYMENTS_FINANCE)
def door(request):
    """
    Somebody has walked in off the street and wants one visit.

    A sauna, a swim or a day in the gym is sold and paid for here and then.
    A massage needs a masseuse and a time, so it goes on to the next screen.
    """
    branch = session.desk_branch(request)
    form = _door_form(request, request.POST or None)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        if data.get("massage_type") is not None:
            return _door_massage_times(
                request,
                full_name=data["full_name"],
                phone=data["phone"],
                massage_type=data["massage_type"],
                method=data["method"],
                day=timezone.localdate(),
            )
        try:
            sale = services.sell_at_the_door(
                by=request.assignment,
                full_name=data["full_name"],
                phone=data["phone"],
                service=data["service"],
                method=data["method"],
                idempotency_key=data["idempotency_key"],
                branch=branch,
            )
        except member_services.InvalidDetails as problem:
            form.add_error(None, _door_error(problem))
        else:
            messages.success(
                request,
                _("%(what)s sold to %(who)s. Send them the receipt.")
                % {"what": data["service"].name, "who": sale.member.full_name},
            )
            return redirect("billing:receipt", public_id=sale.payment.public_id)
    return render(request, "frontdesk/door.html", {"form": form, "branch": branch})


def _door_error(problem) -> str:
    return {
        ("phone", "invalid"): _("Enter a valid phone number, for example 0788 123 456."),
        ("full_name", "required"): _("Enter their name."),
        ("branch", "required"): _("No branch has been set for you. Ask the owner."),
        ("starts_at", "taken"): _("That time has just gone. Pick another one."),
        ("service", "archived"): _("This is no longer sold."),
    }.get((problem.field, problem.reason), _("Check these details."))


def _door_massage_times(request, *, full_name, phone, massage_type, method, day):
    """The free times a walk-in could be put into, with what they owe."""
    branch = session.desk_branch(request)
    slots = (
        massage.free_slots(
            request.gym, branch=branch, massage_type=massage_type, day=day, masseuse=None
        )
        if branch
        else []
    )
    today = timezone.localdate()
    return render(
        request,
        "frontdesk/door_massage.html",
        {
            "full_name": full_name,
            "phone": phone,
            "massage_type": massage_type,
            "method": method,
            "method_label": dict(PaymentMethod.choices).get(method, method),
            "branch": branch,
            "day": day,
            "days": [today + timedelta(days=step) for step in range(3)],
            "today": today,
            "slots": slots,
            "idempotency_key": uuid.uuid4(),
        },
    )


@gym_required(*FRONT_DESK_ROLES)
@module_required(PAYMENTS_FINANCE)
@module_required(TRAINING_CLASSES)
@require_POST
def door_massage(request):
    """
    Book a walk-in into a massage and take the money for it now.

    Pressing a day shows that day's free times. Pressing a time takes the
    money and holds the slot, in one go: a booked time is a masseuse sitting
    waiting, so it is paid for before it is held.
    """
    massage_type = get_object_or_404(
        MassageType.objects.for_gym(request.gym), public_id=request.POST.get("massage_type", "")
    )
    full_name = request.POST.get("full_name", "")
    phone = request.POST.get("phone", "")
    method = request.POST.get("method", "")
    day = parse_date(request.POST.get("day", "")) or timezone.localdate()
    at = parse_time(request.POST.get("at", "") or "")

    if at is None:  # a day was pressed, not a time
        return _door_massage_times(
            request,
            full_name=full_name,
            phone=phone,
            massage_type=massage_type,
            method=method,
            day=day,
        )

    branch = session.desk_branch(request)
    slots = massage.free_slots(
        request.gym, branch=branch, massage_type=massage_type, day=day, masseuse=None
    )
    masseuse = next((slot.masseuse for slot in slots if slot.at == at), None)
    try:
        if masseuse is None:
            raise member_services.InvalidDetails("starts_at", "taken")
        sale = services.book_a_massage_at_the_door(
            by=request.assignment,
            full_name=full_name,
            phone=phone,
            massage_type=massage_type,
            masseuse=masseuse,
            branch=branch,
            day=day,
            at=at,
            method=method,
            idempotency_key=request.POST.get("idempotency_key") or uuid.uuid4(),
        )
    except member_services.InvalidDetails as problem:
        messages.error(request, _door_error(problem))
        return _door_massage_times(
            request,
            full_name=full_name,
            phone=phone,
            massage_type=massage_type,
            method=method,
            day=day,
        )
    messages.success(
        request,
        _("%(what)s booked and paid for %(who)s, %(day)s at %(time)s with %(masseuse)s.")
        % {
            "what": sale.booking.type_name,
            "who": sale.member.full_name,
            "day": _("today") if day == timezone.localdate() else f"{day:%A %d %B}",
            "time": f"{sale.booking.starts_at:%H:%M}",
            "masseuse": sale.booking.masseuse.staff.person.full_name,
        },
    )
    return redirect("billing:receipt", public_id=sale.payment.public_id)


# --- My shift -----------------------------------------------------------------


@gym_required(*FRONT_DESK_ROLES)
@module_required(PAYMENTS_FINANCE)
def my_shift(request):
    """
    What I took in since my shift began, what is still open, and closing it.

    Closing finishes none of the open work: it stays on the desk's home page
    for whoever is on next. It is listed here so that nothing is handed over
    without being seen, and so the person going home can say a word about it to
    the person coming in.
    """
    branch = session.desk_branch(request)
    open_now = services.handover(request.gym, branch)
    if request.method == "POST":
        if open_now.anything_open and not request.POST.get("understood"):
            messages.error(
                request,
                _("Read what is still open and tick the box, so the next person is told."),
            )
            return redirect("frontdesk:my_shift")
        counted = parse_rwf(request.POST.get("counted_cash", ""))
        if counted is None:
            messages.error(request, _("Type the cash you counted in the drawer, in figures."))
            return redirect("frontdesk:my_shift")
        closed = services.close_shift(
            by=request.assignment, branch=branch, counted_cash_rwf=counted
        )
        difference = closed.cash_difference_rwf
        messages.success(
            request,
            _("Shift closed. Hand over %(cash)s RWF in cash.") % {"cash": f"{counted:,}"},
        )
        if difference:
            messages.warning(
                request,
                _("The drawer is %(d)s RWF %(way)s what was recorded. The owner sees this.")
                % {
                    "d": f"{abs(difference):,}",
                    "way": _("over") if difference > 0 else _("short of"),
                },
            )
        if closed.left_open:
            messages.info(
                request,
                _("%(n)s things are still open, and waiting on the desk's home page.")
                % {"n": closed.left_open},
            )
        return redirect("frontdesk:my_shift")
    return render(
        request,
        "frontdesk/my_shift.html",
        {
            "shift": billing.shift_summary(request.gym, request.user.person),
            "handover": open_now,
            "closes": ShiftClose.objects.for_gym(request.gym)
            .filter(person=request.user.person)
            .order_by("-closed_at")[:10],
        },
    )


@gym_required(*CHECK_IN_ROLES)
def member_photo(request, public_id):
    """A member's photo, for staff of their gym only."""
    member = get_object_or_404(Member.objects.for_gym(request.gym), public_id=public_id)
    data = member_portal.photo_of(member)
    if data is None:
        raise Http404("No photo.")
    response = HttpResponse(data, content_type="image/jpeg")
    response["Cache-Control"] = "private, no-store"
    return response


@gym_required(*CHECK_IN_ROLES)
def photo_request(request, public_id):
    """A photo a member sent, for the desk to compare with the person in front of them."""
    data = member_portal.photo_request_bytes(request.gym, public_id)
    if data is None:
        raise Http404("No photo.")
    response = HttpResponse(data, content_type="image/jpeg")
    response["Cache-Control"] = "private, no-store"
    return response


def segno_svg(text: str) -> str:
    return segno.make(text, error="m").svg_inline(
        scale=8, dark="#000000", light="#ffffff", omitsize=True
    )


@gym_required(*FRONT_DESK_ROLES)
def follow_ups(request):
    """Everybody to reach today, not only the first few shown on the desk."""
    if module_plans.staff_tools_resting(request.gym):
        return plan_page(request, "unpaid")
    today = timezone.localdate()
    return render(
        request,
        "frontdesk/follow_ups.html",
        {
            "reminders": services.reminders(request.gym, today, limit=None),
            "lead_reminders": sales.to_reach(request.gym, today),
            "takes_leads": sales.takes_leads(request.gym),
            "today": today,
        },
    )


@gym_required(*FRONT_DESK_ROLES)
@module_required(ATTENDANCE_ACCESS)
def door_log(request):
    """Who came in and who was turned away on a day (decision 0071)."""
    day = parse_date(request.GET.get("day", "") or "") or timezone.localdate()
    branch = _desk_branch(request)
    events = services.door_log(request.gym, day, branch)
    return render(
        request,
        "frontdesk/door_log.html",
        {
            "events": events,
            "day": day,
            "previous": day - timedelta(days=1),
            "next": day + timedelta(days=1) if day < timezone.localdate() else None,
            "came_in": sum(1 for e in events if e.let_in),
            "turned_away": sum(1 for e in events if not e.let_in),
            "nav_section": "checkin",
        },
    )


# --- Working without internet (decision 0072) ---------------------------------------


@gym_required(*CHECK_IN_ROLES)
@module_required(ATTENDANCE_ACCESS)
def offline_desk(request):
    """The desk page that keeps working when the internet is down."""
    return render(request, "frontdesk/offline.html", {"gym": request.gym})


@gym_required(*CHECK_IN_ROLES)
@module_required(ATTENDANCE_ACCESS)
def offline_members(request):
    """The list the offline page keeps on the computer. Names, phone endings and dates only."""
    response = JsonResponse(
        {
            "gym": request.gym.name,
            "made": timezone.now().isoformat(),
            "members": services.offline_list(request.gym, timezone.localdate()),
        }
    )
    response["Cache-Control"] = "no-store"
    return response


@gym_required(*CHECK_IN_ROLES)
@module_required(ATTENDANCE_ACCESS)
@require_POST
def offline_sync(request):
    try:
        items = json.loads(request.body or b"{}").get("items", [])
    except (ValueError, AttributeError):
        return JsonResponse({"error": "bad"}, status=400)
    if not isinstance(items, list):
        return JsonResponse({"error": "bad"}, status=400)
    result = services.sync_offline(by=request.assignment, items=items)
    return JsonResponse(
        {
            "checked_in": result.checked_in,
            "already": result.already,
            "refused": result.refused,
            "cash": result.cash,
        }
    )


def offline_worker(request):
    """The small script that keeps the offline page on the computer."""
    response = render(
        request,
        "frontdesk/offline_sw.js",
        {},
        content_type="application/javascript",
    )
    response["Service-Worker-Allowed"] = "/gym/desk/offline/"
    response["Cache-Control"] = "no-cache"
    return response


@gym_required(*FRONT_DESK_ROLES)
@require_POST
def offline_cash_done(request, public_id):
    cash = get_object_or_404(services.offline_cash_to_record(request.gym), public_id=public_id)
    services.mark_cash_recorded(by=request.assignment, cash=cash)
    return redirect("frontdesk:desk")
