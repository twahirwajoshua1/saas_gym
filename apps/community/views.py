"""
Community pages. Each page is reached three ways (member card, employee card,
coach login); `community_page` works out who is asking and hands the page an
`Actor`. Pages collect input, call a service and render; the rules live in
services.py.
"""

from dataclasses import dataclass
from functools import wraps

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_http_methods

from apps.community import images
from apps.community import services as community
from apps.community.models import Profile
from apps.core import tenant_db
from apps.corporate import services as corporate
from apps.corporate.models import Employee
from apps.gyms import tenancy
from apps.gyms.districts import DISTRICTS
from apps.gyms.models import Gym
from apps.members import services as members
from apps.members.models import Member
from apps.members.services import InvalidDetails

PRIVATE = {"Cache-Control": "no-store", "Referrer-Policy": "same-origin", "X-Robots-Tag": "noindex"}


@dataclass
class Actor:
    """Who is using the community right now, and from which door."""

    profile: Profile
    kind: str  # "m" member card, "e" employee card, "s" coach
    token: str | None
    gym: Gym | None  # the gym this request acts in (its data is the only gym data read)
    member: Member | None = None
    employee: Employee | None = None
    gyms: tuple = ()


def _closed(request, why, status=403):
    response = render(request, "community/closed.html", {"why": why, "ck": "m"}, status=status)
    for header, value in PRIVATE.items():
        response[header] = value
    return response


def _resolve(request, kind, token) -> Actor:
    """Work out who is asking. Raises Http404, PermissionDenied or community.MayNotEnter."""
    if kind == "m":
        gym_id = members.gym_id_for_card(token)
        if gym_id is None:
            raise Http404("No card with this link.")
        tenant_db.set_current_gym(gym_id)
        member = get_object_or_404(
            Member.objects.filter(gym_id=gym_id, card_token=token).select_related("person", "gym")
        )
        profile = community.enter_as_member(member)
        return Actor(profile, "m", token, member.gym, member=member)
    if kind == "e":
        company_id = corporate.company_id_for_card(token)
        if company_id is None:
            raise Http404("No card with this link.")
        tenant_db.set_current_company(company_id)
        employee = get_object_or_404(
            Employee.objects.select_related("person", "company"), card_token=token
        )
        secret = request.COOKIES.get(corporate.card_cookie_name(employee))
        if corporate.card_phone_status(employee, secret) != corporate.CardPhone.THIS:
            raise Http404("This card is set up on another phone.")
        profile, gyms = community.enter_as_employee(employee)
        return Actor(profile, "e", token, gyms[0], employee=employee, gyms=tuple(gyms))
    if not request.user.is_authenticated:
        raise PermissionDenied("Sign in first.")
    assignment = tenancy.current_assignment(request)
    if assignment is None:
        raise PermissionDenied("Choose your gym first.")
    tenant_db.set_current_gym(assignment.gym_id)
    profile = community.enter_as_trainer(assignment)
    return Actor(profile, "s", None, assignment.gym)


def community_page(view):
    """
    Wrap a community page. The page receives (request, actor, ...) and may rely
    on: the person is allowed in, has a username and has given a date of birth.
    `open_page` is for the first-visit screens that come before those.
    """

    @wraps(view)
    def wrapper(request, kind, token=None, **kwargs):
        try:
            actor = _resolve(request, kind, token)
        except community.CommunityOff:
            raise Http404("Community is not switched on.") from None
        except community.MayNotEnter as stop:
            return _closed(request, stop.reason)
        request.actor = actor
        # The screens before the feed: a name, and a date of birth if the gym has none.
        if getattr(view, "needs_setup", True):
            if community.needs_birth_date(actor.profile):
                return redirect(_url(actor, "birth"))
            if not actor.profile.username:
                return redirect(_url(actor, "welcome"))
        return view(request, actor, **kwargs)

    return wrapper


def open_page(view):
    """A page that must work before the setup is finished (the name, the date of birth)."""
    view.needs_setup = False
    return community_page(view)


def _url(actor, name, *args):
    route = f"community:{actor.kind}_{name}"
    return reverse(route, args=([actor.token] if actor.kind != "s" else []) + list(args))


def show(request, actor, template, **context):
    """Render a community page with what every page shares."""
    shared = {
        "actor": actor,
        "profile": actor.profile,
        "ck": actor.kind,
        "ct": actor.token,
        "can_take_part": community.can_take_part(actor.profile),
        "minor": community.is_minor(actor.profile),
    }
    response = render(request, template, {**context, **shared})
    for header, value in PRIVATE.items():
        response[header] = value
    return response


def _problem(error: InvalidDetails) -> str:
    texts = {
        ("username", "invalid"): _("Use 3 to 30 small letters, digits, full stops or underscores."),
        ("username", "reserved"): _("That name is kept for the system. Please pick another."),
        ("username", "taken"): _("Somebody already uses that name. Please pick another."),
        ("about", "too_long"): _("Keep it to 150 characters."),
        ("photo", "too_big"): _("That picture is too large. Try a smaller one."),
        ("photo", "not_a_picture"): _("That file is not a picture."),
        ("photo", "empty"): _("Choose a picture first."),
        ("birth_date", "invalid"): _("That date of birth does not look right."),
        ("district", "invalid"): _("Pick one of the districts in the list."),
    }
    return texts.get((error.field, error.reason), _("Please check what you typed."))


# --- First visit -------------------------------------------------------------------


@open_page
@require_http_methods(["GET", "POST"])
def welcome(request, actor):
    """Choose a name (and, if you like, a picture). Asked once."""
    if actor.profile.username:
        return redirect(_url(actor, "home"))
    error = ""
    if request.method == "POST":
        try:
            community.choose_username(actor.profile, request.POST.get("username", ""))
            upload = request.FILES.get("photo")
            if upload is not None:
                community.set_photo(actor.profile, images.clean_photo(upload.read()))
        except InvalidDetails as problem:
            error = _problem(problem)
        else:
            return redirect(_url(actor, "home"))
    return show(request, actor, "community/welcome.html", error=error)


@open_page
@require_http_methods(["GET", "POST"])
def birth(request, actor):
    """Somebody whose gym never recorded a date of birth gives it, once."""
    if not community.needs_birth_date(actor.profile):
        return redirect(_url(actor, "home"))
    error = ""
    if request.method == "POST":
        try:
            born = community.parse_birth(
                request.POST.get("dob_day"),
                request.POST.get("dob_month"),
                request.POST.get("dob_year"),
            )
            community.set_birth_date(
                actor.profile,
                born=born,
                parent_consent=request.POST.get("parent_consent") == "on",
                member=actor.member,
            )
        except InvalidDetails as problem:
            error = _problem(problem)
        else:
            return redirect(_url(actor, "home"))
    return show(
        request,
        actor,
        "community/birth.html",
        error=error,
        days=range(1, 32),
        years=community.birth_years(),
        months=community.MONTH_NAMES,
    )


# --- Home, people, profile -----------------------------------------------------------


@community_page
@require_GET
def home(request, actor):
    return show(request, actor, "community/home.html")


@community_page
@require_GET
def me(request, actor):
    return show(request, actor, "community/person.html", person=actor.profile, own=True)


@community_page
@require_http_methods(["GET", "POST"])
def me_edit(request, actor):
    error = ""
    if request.method == "POST":
        try:
            community.set_about(actor.profile, request.POST.get("about", ""))
            upload = request.FILES.get("photo")
            if upload is not None:
                community.set_photo(actor.profile, images.clean_photo(upload.read()))
            if request.POST.get("remove_photo") == "on":
                community.set_photo(actor.profile, None)
        except InvalidDetails as problem:
            error = _problem(problem)
        else:
            messages.success(request, _("Saved."))
            return redirect(_url(actor, "me"))
    return show(request, actor, "community/me_edit.html", error=error)


@community_page
@require_GET
def person(request, actor, username):
    other = get_object_or_404(
        Profile.objects.filter(removed_at__isnull=True), username=username.lower()
    )
    return show(
        request, actor, "community/person.html", person=other, own=other.pk == actor.profile.pk
    )


@community_page
@require_GET
def photo(request, actor, username):
    """A profile picture. Only somebody in the community may see it."""
    owner = get_object_or_404(
        Profile.objects.filter(removed_at__isnull=True), username=username.lower()
    )
    if not owner.photo:
        raise Http404("No picture.")
    response = HttpResponse(bytes(owner.photo), content_type="image/jpeg")
    response["Cache-Control"] = "private, max-age=300"
    return response


# --- Find a gym --------------------------------------------------------------------------


@community_page
@require_GET
def find_gym(request, actor):
    """
    Gyms whose public page is on. "Use my location" sends the point once with
    this request; it is used to sort the answer and is never stored.
    """
    district = request.GET.get("district", "")
    point = community.parse_point(request.GET.get("lat"), request.GET.get("lon"))
    error = ""
    try:
        found = community.find_gyms(district=district, near=point)
    except InvalidDetails as problem:
        found, error = [], _problem(problem)
    return show(
        request,
        actor,
        "community/find_gym.html",
        found=found,
        districts=DISTRICTS,
        district=district,
        located=point is not None,
        error=error,
    )
