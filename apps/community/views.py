"""
Community pages. Each page is reached three ways (member card, employee card,
coach login); `community_page` works out who is asking and hands the page an
`Actor`. Pages collect input, call a service and render; the rules live in
services.py.
"""

import json
import uuid
from dataclasses import dataclass
from functools import wraps

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.community import (
    challenges,
    competitions,
    experts,
    images,
    moderation,
    nutrition,
    posts,
    push,
    social,
)
from apps.community import services as community
from apps.community.models import (
    Crew,
    FoodItem,
    Message,
    NutritionQuestion,
    Post,
    PostKind,
    Profession,
    Profile,
    ReportReason,
    Topic,
    Unit,
    WitnessRequest,
)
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
    if kind == "x":
        # An expert the platform team signed up: no gym, their own link (2026-12-24).
        access = experts.access_for_token(token)
        if access is None:
            raise Http404("No expert with this link.")
        return Actor(experts.enter_as_expert(access), "x", token, None)
    if not request.user.is_authenticated:
        raise PermissionDenied("Sign in first.")
    assignment = tenancy.current_assignment(request)
    if assignment is None:
        raise PermissionDenied("Choose your gym first.")
    tenant_db.set_current_gym(assignment.gym_id)
    profile = community.enter_as_staff(assignment)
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
        "unread": community.unread_count(actor.profile),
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
        ("text", "too_long"): _("Keep it to 2,000 characters."),
        ("text", "empty"): _("Write something, add a link or add a picture."),
        ("topic", "invalid"): _("Pick a topic."),
        ("kind", "invalid"): _("Pick what you are sharing."),
        ("link_url", "invalid"): _("That does not look like a web address."),
        ("link_url", "not_recognised"): _(
            "We can show links from YouTube, Instagram, Facebook, Threads and TikTok."
        ),
        ("post", "gone"): _("That post is no longer there."),
        ("unit", "invalid"): _("Pick what the challenge is measured in."),
        ("ends_on", "in_the_past"): _("The last day cannot be in the past."),
        ("result", "not_a_number"): _("Enter your result as a number."),
        ("result", "out_of_range"): _("That result does not look right."),
        ("challenge", "closed"): _("This challenge has ended."),
        ("challenge", "gone"): _("That challenge is no longer there."),
        ("coach", "not_at_your_gym"): _("Pick one of the coaches from your gym."),
        ("coach", "not_a_coach"): _("Pick one of the coaches from your gym."),
        ("post", "cannot_witness"): _("A coach can witness a challenge or a record."),
        ("post", "cannot_verify"): _("A coach can verify a record or a challenge entry."),
        ("post", "not_verified_by_you"): _("You have not verified that post."),
        ("event", "invalid"): _("That did not work."),
        ("crew", "you_are_in_too_many"): _("You can be in up to 5 crews. Leave one first."),
        ("crew", "they_are_in_too_many"): _("That person is already in 5 crews."),
        ("crew", "crew_is_full"): _("This crew is full. A crew has at most 21 people."),
        ("crew", "already_in"): _("They are already in this crew."),
        ("crew", "no_invite"): _("That invitation is no longer there."),
        ("crew", "invalid"): _("That did not work. Check the name and try again."),
        ("profession", "invalid"): _("Pick your profession."),
        ("profession", "already_asked"): _("You have already asked, or you are already verified."),
        ("name", "required"): _("Give the crew a name."),
        ("name", "too_long"): _("Keep the crew's name to 40 characters."),
        ("name", "blocked"): _("Please leave out rude or abusive words."),
        ("place", "invalid"): _("Say where you will meet, in up to 80 characters."),
        ("starts_at", "invalid"): _("Pick a day and time that is still to come."),
        ("note", "too_long"): _("Keep the note to 100 characters."),
        ("post", "meetup_over"): _("That meet-up has already started."),
        ("message", "empty"): _("Write a message first."),
        ("message", "too_long"): _("Keep a message to 1,000 characters."),
        ("message", "waiting"): _("You can write again once they accept your message."),
        ("message", "no_request"): _("There is no message request to answer."),
        ("message", "invalid"): _("That message could not be sent."),
        ("text", "blocked"): _("Please leave out rude or abusive words."),
        ("message", "blocked"): _("Please leave out rude or abusive words."),
        ("username", "blocked"): _("Please pick a name without rude or abusive words."),
        ("about", "blocked"): _("Please leave out rude or abusive words."),
        ("place", "blocked"): _("Please leave out rude or abusive words."),
        ("note", "blocked"): _("Please leave out rude or abusive words."),
        ("report", "already"): _("You have already reported this. Thank you."),
        ("report", "invalid"): _("That cannot be reported."),
        ("reason", "invalid"): _("Pick a reason."),
        ("trainer", "not_a_coach"): _("You can follow coaches and gyms only."),
        ("trainer", "yourself"): _("You cannot follow yourself."),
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


def _page_number(text) -> int:
    try:
        return max(1, int(text))
    except (TypeError, ValueError):
        return 1


def _back(request, actor, fallback="home"):
    """Where to go after a button: the page it was on, if that is one of ours."""
    target = request.POST.get("next", "")
    if target and url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}):
        return redirect(target)
    return redirect(_url(actor, fallback))


@community_page
@require_GET
def home(request, actor):
    which = request.GET.get("feed", "all")
    topic = request.GET.get("topic", "")
    query = request.GET.get("q", "")
    page_number = _page_number(request.GET.get("page"))
    try:
        found = posts.feed(actor.profile, which=which, topic=topic, query=query, page=page_number)
    except InvalidDetails:
        return redirect(_url(actor, "home"))
    cards = posts.decorate(found.posts)
    posts.mark_new(actor.profile, cards)
    if page_number == 1 and not query and not topic:
        posts.feed_opened(actor.profile)
    return show(
        request,
        actor,
        "community/home.html",
        tab="home",
        cards=cards,
        feed=which,
        topic=topic,
        q=query,
        page=found,
        topics=Topic.choices,
        embeds=posts.embed_kinds(cards),
        next=request.get_full_path(),
    )


@community_page
@require_http_methods(["GET", "POST"])
def post_new(request, actor):
    """Share a tip, a tutorial or a personal record (the gym: a tip or a tutorial)."""
    error = ""
    # A coach the owner allowed may also post as the gym; the gym's own door always does.
    staff = tenancy.current_assignment(request) if actor.kind == "s" else None
    as_gym_allowed = bool(staff) and not actor.profile.is_gym and community.may_post_for_gym(staff)
    if request.method == "POST":
        try:
            upload = request.FILES.get("photo")
            details = {
                "kind": request.POST.get("kind", ""),
                "topic": request.POST.get("topic", ""),
                "text": request.POST.get("text", ""),
                "link_url": request.POST.get("link_url", ""),
                "photo": upload.read() if upload is not None else None,
            }
            if actor.profile.is_gym or (as_gym_allowed and request.POST.get("as_gym")):
                made = posts.create_gym_post(by=staff, **details)
            else:
                made = posts.create_post(actor.profile, **details)
        except InvalidDetails as problem:
            error = _problem(problem)
        else:
            messages.success(request, _("Shared."))
            return redirect(_url(actor, "post", made.public_id))
    return show(
        request,
        actor,
        "community/post_new.html",
        tab="home",
        error=error,
        kinds=[
            (k, PostKind(k).label)
            for k in (posts.GYM_KINDS if actor.profile.is_gym else posts.PLAIN_KINDS)
        ],
        as_gym_allowed=as_gym_allowed,
        topics=Topic.choices,
        picked=request.POST,
    )


@community_page
@require_GET
def post(request, actor, public_id):
    try:
        card = posts.one_post(actor.profile, public_id)
    except Post.DoesNotExist:
        raise Http404("No such post.") from None
    cards = posts.decorate([card])
    mine = actor.profile
    try:
        challenges.record_view(mine, card, "opened")
    except InvalidDetails:
        pass
    extra = {}
    if card.kind == PostKind.CHALLENGE:
        extra["board"] = posts.decorate(challenges.leaderboard(card))
        extra["open"] = challenges.is_open(card)
        extra["coaches"] = challenges.coaches_for(mine)
    if card.kind in (PostKind.RECORD, PostKind.ENTRY):
        extra["can_verify"] = challenges.can_verify(mine, card)
        extra["verified_by_me"] = card.verified_by is not None and card.verified_by.pk == mine.pk
    if card.kind == PostKind.MEETUP:
        extra["joins"] = social.joins_for(card)
        extra["joined"] = social.has_joined(mine, card)
        extra["meetup_over"] = card.starts_at <= timezone.now()
    if card.kind == PostKind.RECORD and card.author_id == mine.pk:
        extra["coaches"] = challenges.coaches_for(mine)
    return show(
        request,
        actor,
        "community/post.html",
        tab="home",
        cards=cards,
        card=cards[0],
        embeds=posts.embed_kinds(cards + extra.get("board", [])),
        next=request.get_full_path(),
        **extra,
    )


def _act_on_post(request, actor, public_id, action):
    """Run one of the small post buttons (like, save, delete) and go back."""
    target = get_object_or_404(Post, public_id=public_id)
    try:
        action(actor.profile, target)
    except InvalidDetails as problem:
        messages.error(request, _problem(problem))
    return _back(request, actor)


@community_page
@require_POST
def post_like(request, actor, public_id):
    on = request.POST.get("on") == "1"
    return _act_on_post(
        request, actor, public_id, lambda profile, target: posts.set_like(profile, target, on)
    )


@community_page
@require_POST
def post_save(request, actor, public_id):
    on = request.POST.get("on") == "1"
    return _act_on_post(
        request, actor, public_id, lambda profile, target: posts.set_save(profile, target, on)
    )


@community_page
@require_POST
def post_delete(request, actor, public_id):
    response = _act_on_post(request, actor, public_id, posts.delete_post)
    messages.success(request, _("Deleted."))
    return response


@community_page
@require_POST
def follow(request, actor, username):
    coach = get_object_or_404(
        Profile.objects.filter(removed_at__isnull=True), username=username.lower()
    )
    try:
        posts.set_follow(actor.profile, coach, request.POST.get("on") == "1")
    except InvalidDetails as problem:
        messages.error(request, _problem(problem))
    return _back(request, actor)


@community_page
@require_GET
def saved(request, actor):
    cards = posts.decorate(posts.saved_posts(actor.profile)[:60])
    return show(
        request,
        actor,
        "community/saved.html",
        tab="me",
        cards=cards,
        embeds=posts.embed_kinds(cards),
        next=request.get_full_path(),
    )


@community_page
@require_GET
def post_photo(request, actor, public_id):
    """The picture of a post: for people in the community, and only while the post is shown."""
    target = get_object_or_404(posts.visible_posts(), public_id=public_id)
    if not target.photo:
        raise Http404("No picture.")
    response = HttpResponse(bytes(target.photo), content_type="image/jpeg")
    response["Cache-Control"] = "private, max-age=300"
    return response


def _person_page(request, actor, other):
    cards = posts.decorate(posts.posts_by(other, actor.profile))
    own = other.pk == actor.profile.pk
    return show(
        request,
        actor,
        "community/person.html",
        tab="me" if own else "home",
        person=other,
        own=own,
        following=other.is_official and posts.is_following(actor.profile, other),
        my_crews=[]
        if own or not community.can_take_part(actor.profile) or other.is_gym
        else social.crews_i_can_invite_to(actor.profile, other),
        crew_count=len(social.crews_of(actor.profile)) if own else None,
        reliability=competitions.meetup_reliability(other) if own else None,
        my_streak=competitions.streak(other) if own else None,
        my_badges=competitions.badges_for(competitions.streak(other)) if own else [],
        cards=cards,
        embeds=posts.embed_kinds(cards),
        next=request.get_full_path(),
    )


@community_page
@require_GET
def me(request, actor):
    return _person_page(request, actor, actor.profile)


@community_page
@require_http_methods(["GET", "POST"])
def verify_apply(request, actor):
    """Ask for a verified badge: pick a profession and send a picture of the proof."""
    if actor.profile.person_id is None:
        raise Http404("The gym has no professional badge.")
    error = ""
    if request.method == "POST":
        try:
            upload = request.FILES.get("proof")
            experts.apply(
                actor.profile,
                profession=request.POST.get("profession", ""),
                proof=upload.read() if upload is not None else None,
                note=request.POST.get("note", ""),
            )
        except InvalidDetails as problem:
            error = _problem(problem)
        else:
            messages.success(request, _("Sent. We will check it and tell you."))
            return redirect(_url(actor, "verify"))
    return show(
        request,
        actor,
        "community/verify.html",
        tab="me",
        credential=experts.credential_of(actor.profile),
        professions=Profession.choices,
        error=error,
        picked=request.POST,
    )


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
    return _person_page(request, actor, other)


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


# --- Challenges, verification, witnessing, figures -------------------------------------------


def _parse_day(text):
    from datetime import date

    try:
        return date.fromisoformat(text) if text else None
    except ValueError:
        return None


@community_page
@require_http_methods(["GET", "POST"])
def challenge_new(request, actor):
    """Start a challenge: what is measured, which way is better, and the last day."""
    error = ""
    if request.method == "POST":
        try:
            upload = request.FILES.get("photo")
            made = challenges.create_challenge(
                actor.profile,
                topic=request.POST.get("topic", ""),
                text=request.POST.get("text", ""),
                unit=request.POST.get("unit", ""),
                higher_is_better=request.POST.get("better", "higher") == "higher",
                ends_on=_parse_day(request.POST.get("ends_on")),
                link_url=request.POST.get("link_url", ""),
                photo=upload.read() if upload is not None else None,
            )
        except InvalidDetails as problem:
            error = _problem(problem)
        else:
            messages.success(request, _("Challenge started."))
            return redirect(_url(actor, "post", made.public_id))
    return show(
        request,
        actor,
        "community/challenge_new.html",
        tab="home",
        error=error,
        units=Unit.choices,
        topics=Topic.choices,
        picked=request.POST,
    )


@community_page
@require_POST
def entry_new(request, actor, public_id):
    challenge = get_object_or_404(Post, public_id=public_id, kind=PostKind.CHALLENGE)
    try:
        upload = request.FILES.get("photo")
        entered = challenges.enter_challenge(
            actor.profile,
            challenge,
            result=request.POST.get("result", ""),
            text=request.POST.get("text", ""),
            link_url=request.POST.get("link_url", ""),
            photo=upload.read() if upload is not None else None,
        )
    except InvalidDetails as problem:
        messages.error(request, _problem(problem))
        return redirect(_url(actor, "post", challenge.public_id))
    messages.success(request, _("Your result is posted."))
    return redirect(_url(actor, "post", entered.public_id))


@community_page
@require_POST
def post_verify(request, actor, public_id):
    target = get_object_or_404(Post, public_id=public_id)
    try:
        challenges.verify(actor.profile, target, gym=actor.gym)
    except InvalidDetails as problem:
        messages.error(request, _problem(problem))
    else:
        messages.success(request, _("Verified."))
    return _back(request, actor)


@community_page
@require_POST
def post_unverify(request, actor, public_id):
    target = get_object_or_404(Post, public_id=public_id)
    try:
        challenges.withdraw(actor.profile, target, gym=actor.gym)
    except InvalidDetails as problem:
        messages.error(request, _problem(problem))
    else:
        messages.success(request, _("Your verification is withdrawn."))
    return _back(request, actor)


@community_page
@require_POST
def witness_ask(request, actor, public_id):
    target = get_object_or_404(Post, public_id=public_id)
    coach = Profile.objects.filter(
        username=request.POST.get("coach", "").lower(), kind="trainer"
    ).first()
    try:
        if coach is None:
            raise InvalidDetails("coach", "not_a_coach")
        challenges.request_witness(actor.profile, coach, target)
    except InvalidDetails as problem:
        messages.error(request, _problem(problem))
    else:
        messages.success(request, _("Your coach has been asked to come and witness."))
    return _back(request, actor)


@community_page
@require_GET
def witness_list(request, actor):
    asked = challenges.witness_requests_for(actor.profile) if actor.profile.is_trainer else []
    return show(request, actor, "community/witness_list.html", tab="home", asked=asked)


@community_page
@require_POST
def witness_close(request, actor, request_id):
    asked = get_object_or_404(WitnessRequest, pk=request_id)
    challenges.close_witness(actor.profile, asked)
    return redirect(_url(actor, "witness_list"))


@community_page
@require_POST
def post_seen(request, actor, public_id):
    """The page tells us a post was opened or played to the end. Counted once per person."""
    target = get_object_or_404(Post, public_id=public_id)
    try:
        challenges.record_view(actor.profile, target, request.POST.get("event", ""))
    except InvalidDetails:
        return HttpResponse(status=204)
    if request.POST.get("event") == "done":
        messages.success(request, _("Marked as done."))
        return _back(request, actor)
    return HttpResponse(status=204)


@community_page
@require_GET
def stats(request, actor):
    """Figures for my own posts. Counts only."""
    return show(
        request,
        actor,
        "community/stats.html",
        tab="me",
        rows=challenges.own_figures(actor.profile),
    )


@community_page
@require_GET
def notifications(request, actor):
    """What happened for me. Opening the page marks everything as read."""
    rows = community.notifications_for(actor.profile)
    shown = list(rows)
    community.mark_notifications_read(actor.profile)
    return show(
        request,
        actor,
        "community/notifications.html",
        tab="home",
        rows=shown,
        push_key=push.public_key(),
        subscribed=push.is_subscribed(actor.profile),
    )


# --- Crew, meet-ups, messages ----------------------------------------------------------------


def _person(username):
    return get_object_or_404(Profile, username=username, removed_at__isnull=True)


def _is_uuid(text) -> bool:
    try:
        uuid.UUID(str(text))
    except ValueError:
        return False
    return True


def _my_crew(actor, public_id):
    """A crew I am in; anybody else gets "not found" so a crew's existence stays private."""
    found = Crew.objects.filter(public_id=public_id, members__profile=actor.profile).first()
    if found is None:
        raise Http404("No such crew.")
    return found


@community_page
@require_http_methods(["GET", "POST"])
def crew(request, actor):
    """My crews, the invitations waiting for me, and a box to start a new crew."""
    error = ""
    if request.method == "POST":
        try:
            made = social.create_crew(actor.profile, request.POST.get("name", ""))
        except InvalidDetails as problem:
            error = _problem(problem)
        else:
            return redirect(_url(actor, "crew_detail", made.public_id))
    return show(
        request,
        actor,
        "community/crew.html",
        tab="me",
        rows=social.crew_rows(actor.profile),
        invites=social.invites_for(actor.profile),
        crews_max=social.CREWS_MAX,
        crew_max=social.CREW_MAX,
        error=error,
        picked=request.POST,
    )


@community_page
@require_http_methods(["GET", "POST"])
def crew_detail(request, actor, public_id):
    """One crew: its chat, its people, and what its admin can do."""
    group = _my_crew(actor, public_id)
    error = ""
    if request.method == "POST":
        try:
            social.say(actor.profile, group, request.POST.get("text", ""))
        except InvalidDetails as problem:
            error = _problem(problem)
        else:
            return redirect(_url(actor, "crew_detail", group.public_id))
    people = social.people_in(group)
    together = nutrition.trained_together(actor.profile, people, actor.gym)
    for person in people:
        person.together_days = together.get(person.person_id, 0)
    return show(
        request,
        actor,
        "community/crew_detail.html",
        tab="me",
        group=group,
        lines=social.chat(actor.profile, group),
        people=people,
        place=social.my_place(actor.profile, group),
        is_admin=group.admin_id == actor.profile.pk,
        crew_max=social.CREW_MAX,
        error=error,
    )


@community_page
@require_POST
def crew_invite(request, actor, public_id):
    group = _my_crew(actor, public_id)
    username = request.POST.get("username", "").strip().lower().lstrip("@")
    other = Profile.objects.filter(username=username, removed_at__isnull=True).first()
    try:
        if other is None:
            raise InvalidDetails("crew", "invalid")
        way = social.invite(actor.profile, group, other)
    except InvalidDetails as problem:
        messages.error(request, _problem(problem))
    else:
        messages.success(
            request, _("They are in the crew.") if way == "added" else _("Invitation sent.")
        )
    return redirect(_url(actor, "crew_detail", group.public_id))


@community_page
@require_POST
def crew_ask(request, actor, username):
    """From somebody's page: pick one of my crews and ask them into it."""
    other = _person(username)
    group = (
        Crew.objects.filter(
            public_id=request.POST.get("crew", ""), members__profile=actor.profile
        ).first()
        if _is_uuid(request.POST.get("crew", ""))
        else None
    )
    try:
        if group is None:
            raise InvalidDetails("crew", "invalid")
        way = social.invite(actor.profile, group, other)
    except InvalidDetails as problem:
        messages.error(request, _problem(problem))
    else:
        messages.success(
            request, _("They are in the crew.") if way == "added" else _("Invitation sent.")
        )
    return _back(request, actor)


@community_page
@require_POST
def crew_answer(request, actor, public_id):
    """Accept or quietly decline an invitation."""
    group = get_object_or_404(Crew, public_id=public_id)
    try:
        if request.POST.get("answer") == "accept":
            social.accept_invite(actor.profile, group)
            messages.success(request, _("You are in the crew."))
            return redirect(_url(actor, "crew_detail", group.public_id))
        social.decline_invite(actor.profile, group)
        messages.success(request, _("Done."))
    except InvalidDetails as problem:
        messages.error(request, _problem(problem))
    return redirect(_url(actor, "crew"))


@community_page
@require_POST
def crew_leave(request, actor, public_id):
    group = _my_crew(actor, public_id)
    social.leave(actor.profile, group)
    messages.success(request, _("You left the crew."))
    return redirect(_url(actor, "crew"))


@community_page
@require_POST
def crew_remove(request, actor, public_id, username):
    group = _my_crew(actor, public_id)
    try:
        social.remove(actor.profile, group, _person(username))
    except InvalidDetails as problem:
        messages.error(request, _problem(problem))
    else:
        messages.success(request, _("Done."))
    return redirect(_url(actor, "crew_detail", group.public_id))


@community_page
@require_POST
def crew_mute(request, actor, public_id):
    group = _my_crew(actor, public_id)
    social.set_muted(actor.profile, group, request.POST.get("mute") == "1")
    messages.success(request, _("Saved."))
    return redirect(_url(actor, "crew_detail", group.public_id))


@community_page
@require_http_methods(["GET", "POST"])
def meetup_new(request, actor):
    from datetime import datetime

    error = ""
    if request.method == "POST":
        try:
            try:
                when = datetime.fromisoformat(request.POST.get("starts_at", ""))
                when = timezone.make_aware(when) if timezone.is_naive(when) else when
            except ValueError:
                when = None
            made = social.create_meetup(
                actor.profile,
                topic=request.POST.get("topic", ""),
                text=request.POST.get("text", ""),
                starts_at=when,
                place=request.POST.get("place", ""),
            )
        except InvalidDetails as problem:
            error = _problem(problem)
        else:
            messages.success(request, _("Meet-up shared."))
            return redirect(_url(actor, "post", made.public_id))
    return show(
        request,
        actor,
        "community/meetup_new.html",
        tab="home",
        error=error,
        topics=Topic.choices,
        picked=request.POST,
    )


@community_page
@require_POST
def meetup_join(request, actor, public_id):
    target = get_object_or_404(Post, public_id=public_id)
    try:
        if request.POST.get("leave"):
            social.leave_meetup(actor.profile, target)
            messages.success(request, _("You are not coming. Thanks for telling people."))
        else:
            social.join_meetup(actor.profile, target, request.POST.get("note", ""))
            messages.success(request, _("You are in."))
    except InvalidDetails as problem:
        messages.error(request, _problem(problem))
    return redirect(_url(actor, "post", target.public_id))


@community_page
@require_GET
def inbox(request, actor):
    return show(request, actor, "community/inbox.html", tab="me", box=social.inbox(actor.profile))


@community_page
@require_http_methods(["GET", "POST"])
def thread(request, actor, username):
    other = _person(username)
    if other.pk == actor.profile.pk:
        raise Http404("No such person.")
    error = ""
    if request.method == "POST":
        try:
            social.send_message(actor.profile, other, request.POST.get("text", ""))
        except InvalidDetails as problem:
            error = _problem(problem)
        else:
            return redirect(_url(actor, "thread", other.username))
    return show(
        request,
        actor,
        "community/thread.html",
        tab="me",
        other=other,
        thread_messages=social.thread(actor.profile, other),
        way=social.can_send(actor.profile, other),
        asking=social.request_from(actor.profile, other),
        error=error,
    )


@community_page
@require_POST
def request_answer(request, actor, username):
    other = _person(username)
    try:
        social.answer_request(actor.profile, other, accept=request.POST.get("answer") == "accept")
    except InvalidDetails as problem:
        messages.error(request, _problem(problem))
        return redirect(_url(actor, "inbox"))
    if request.POST.get("answer") == "accept":
        return redirect(_url(actor, "thread", other.username))
    return redirect(_url(actor, "inbox"))


# --- Reporting ---------------------------------------------------------------------------------


@community_page
@require_http_methods(["GET", "POST"])
def report_new(request, actor, what, ref):
    """Report a post, a message sent to me, or a person. Staff read it; the gym never sees it."""
    target = {}
    if what == "post":
        target["post"] = get_object_or_404(Post, public_id=ref)
        label = _("this post")
    elif what == "person":
        target["profile"] = _person(ref)
        label = f"@{ref}"
    elif what == "message":
        target["message"] = get_object_or_404(Message, pk=ref, recipient=actor.profile)
        label = _("this message")
    else:
        raise Http404("Nothing to report.")
    error = ""
    if request.method == "POST":
        try:
            moderation.report(
                actor.profile,
                reason=request.POST.get("reason", ""),
                note=request.POST.get("note", ""),
                **target,
            )
        except InvalidDetails as problem:
            error = _problem(problem)
            if (problem.field, problem.reason) == ("report", "already"):
                messages.info(request, error)
                return redirect(_url(actor, "home"))
        else:
            messages.success(request, _("Thank you. Our team will look at it."))
            return redirect(_url(actor, "home"))
    return show(
        request,
        actor,
        "community/report_new.html",
        tab="home",
        error=error,
        label=label,
        reasons=ReportReason.choices,
        picked=request.POST,
    )


# --- Phone notifications and the installable app ------------------------------------------------


def _json_body(request):
    try:
        data = json.loads(request.body or b"{}")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


@community_page
@require_POST
def push_subscribe(request, actor):
    data = _json_body(request)
    keys = data.get("keys") if isinstance(data.get("keys"), dict) else {}
    try:
        push.subscribe(
            actor.profile,
            endpoint=str(data.get("endpoint", "")),
            p256dh=str(keys.get("p256dh", "")),
            auth=str(keys.get("auth", "")),
            open_url=_url(actor, "home"),
        )
    except InvalidDetails:
        return HttpResponse(status=400)
    return HttpResponse(status=204)


@community_page
@require_POST
def push_unsubscribe(request, actor):
    push.unsubscribe(actor.profile, str(_json_body(request).get("endpoint", "")))
    return HttpResponse(status=204)


@community_page
@require_GET
def install(request, actor):
    """How to put this on the phone's home screen, step by step."""
    return show(request, actor, "community/install.html", tab="me")


@require_GET
def service_worker(request):
    """The service worker. It must come from the top of the site so it covers every page."""
    response = render(request, "community/sw.js", content_type="text/javascript; charset=utf-8")
    response["Service-Worker-Allowed"] = "/"
    response["Cache-Control"] = "no-cache"
    return response


# --- Competitions ------------------------------------------------------------------------------


@community_page
@require_GET
def leaderboards(request, actor):
    """This gym's top 5 for visits, weight and each class type. Usernames and percentages only."""
    period = request.GET.get("period", "week")
    period = period if period in competitions.PERIODS else "week"
    if actor.gym is None:  # an expert with no gym has no gym leaderboard
        return redirect(_url(actor, "home"))
    return show(
        request,
        actor,
        "community/leaderboards.html",
        tab="home",
        period=period,
        gym_name=actor.gym.name,
        attendance=competitions.attendance_board(actor.profile, actor.gym, period),
        weight=competitions.weight_boards(actor.profile, actor.gym),
        classes=competitions.class_boards(actor.profile, actor.gym, period),
    )


@community_page
@require_GET
def crew_activity(request, actor, public_id):
    group = _my_crew(actor, public_id)
    if actor.gym is None:
        return redirect(_url(actor, "crew_detail", group.public_id))
    return show(
        request,
        actor,
        "community/crew_activity.html",
        tab="me",
        group=group,
        activity=competitions.crew_activity(actor.profile, actor.gym, social.people_in(group)),
    )


@community_page
@require_POST
def hide_activity(request, actor):
    competitions.set_hide_activity(actor.profile, request.POST.get("hide") == "1")
    messages.success(request, _("Saved."))
    return _back(request, actor, "me")


# --- Food and people (decision 0052, ideas 1–4) ----------------------------------

NUTRITION_ERRORS = {
    ("question", "too_many"): _("You can ask two questions a week."),
    ("question", "required"): _("Write your question."),
    ("answer", "required"): _("Write the answer."),
    ("answer", "already"): _("Someone already answered this one."),
    ("kcal", "invalid"): _("Give the energy as a whole number of kcal."),
}


def _nutrition_problem(error: InvalidDetails) -> str:
    return NUTRITION_ERRORS.get((error.field, error.reason)) or _problem(error)


@community_page
@require_http_methods(["GET", "POST"])
def foods(request, actor):
    """Rwandan foods, each signed by the verified nutritionist who added it."""
    expert = nutrition.is_nutritionist(actor.profile)
    if request.method == "POST":
        try:
            if request.POST.get("action") == "withdraw":
                food = get_object_or_404(FoodItem, public_id=request.POST.get("food"))
                nutrition.withdraw_food(actor.profile, food)
            else:
                nutrition.add_food(
                    actor.profile,
                    name=request.POST.get("name", ""),
                    portion=request.POST.get("portion", ""),
                    kcal=request.POST.get("kcal", ""),
                    note=request.POST.get("note", ""),
                )
                messages.success(request, _("Added, with your name on it."))
        except InvalidDetails as problem:
            messages.error(request, _nutrition_problem(problem))
        return redirect(_url(actor, "foods"))
    query = request.GET.get("q", "")
    return show(
        request,
        actor,
        "community/foods.html",
        tab="home",
        foods=nutrition.foods(query),
        query=query,
        expert=expert,
    )


@community_page
@require_http_methods(["GET", "POST"])
def ask_nutritionist(request, actor):
    """Questions asked in public, answered by verified nutritionists."""
    expert = nutrition.is_nutritionist(actor.profile)
    if request.method == "POST":
        action = request.POST.get("action")
        try:
            if action == "ask":
                nutrition.ask(actor.profile, request.POST.get("question", ""))
                messages.success(request, _("Sent. A verified nutritionist answers here."))
            elif action in ("answer", "hide"):
                question = get_object_or_404(
                    NutritionQuestion, public_id=request.POST.get("question_id")
                )
                if action == "answer":
                    nutrition.answer(actor.profile, question, request.POST.get("answer", ""))
                    messages.success(request, _("Answer published."))
                else:
                    nutrition.hide_question(actor.profile, question)
        except InvalidDetails as problem:
            messages.error(request, _nutrition_problem(problem))
        return redirect(_url(actor, "ask_nutritionist"))
    return show(
        request,
        actor,
        "community/ask_nutritionist.html",
        tab="home",
        answered=nutrition.answered(),
        waiting=nutrition.waiting() if expert else [],
        mine=nutrition.mine_waiting(actor.profile),
        expert=expert,
    )


@community_page
@require_http_methods(["GET", "POST"])
def buddies(request, actor):
    """Gym-buddy suggestions: opt-in, same gym, from real check-in times."""
    if request.method == "POST":
        nutrition.set_buddy_suggestions(actor.profile, request.POST.get("on") == "yes")
        return redirect(_url(actor, "buddies"))
    return show(
        request,
        actor,
        "community/buddies.html",
        tab="me",
        suggestions=nutrition.buddy_suggestions(actor.profile, actor.gym),
    )
