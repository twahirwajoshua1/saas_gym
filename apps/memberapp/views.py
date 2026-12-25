"""
The member's card page and the card API, opened without signing in, and the
staff panel for sharing a member's card link.

Opening a card: the token in the link is checked with the database's narrow
card lookup (see members.services.gym_id_for_card). Only then is the database
told which gym this request acts for, exactly as signing in does for staff.
"""

from datetime import date, timedelta
from functools import wraps
from urllib.parse import quote

from django.contrib import messages
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.templatetags.static import static
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.attendance import services as attendance
from apps.billing import services as billing
from apps.classes import services as classes
from apps.classes.models import ClassSession, PersonalSession, TrainerProfile
from apps.coins import services as coins
from apps.community import services as community
from apps.community import social
from apps.core import streaks, tenant_db
from apps.core.templatetags.phones import phone_masked
from apps.frontdesk import services as frontdesk
from apps.frontdesk.models import ProblemKind, ScanProblem
from apps.gyms.districts import DISTRICTS
from apps.gyms.models import Branch
from apps.gyms.permissions import FRONT_DESK_ROLES, MANAGER_ROLES, OWNER_ONLY
from apps.gyms.tenancy import gym_required
from apps.memberapp import services
from apps.members import portal as member_portal
from apps.members import services as members
from apps.members.forms import BirthFields
from apps.members.models import (
    Announcement,
    Gender,
    Member,
    Package,
    PaymentNotice,
    PhoneChangeRequest,
    PhotoChangeRequest,
    SelfCheckIn,
    SupportKind,
    SupportMessage,
)
from apps.mobilemoney import services as mobile_money
from apps.modules import services as module_services
from apps.modules.catalog import TRAINING_CLASSES
from apps.people import email as people_email
from apps.training import services as training

PRIVATE_HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "same-origin",
    "X-Robots-Tag": "noindex, nofollow",
}


def _member_for_token(token: str) -> Member:
    gym_id = members.gym_id_for_card(token)
    if gym_id is None:
        raise Http404("No card with this link.")
    tenant_db.set_current_gym(gym_id)
    queryset = Member.objects.filter(gym_id=gym_id, card_token=token)
    return get_object_or_404(queryset.select_related("person", "gym"))


COOKIE = "gymos_member"
COOKIE_AGE = 60 * 60 * 24 * 365


def _remember(response, request, token):
    """
    Remember which member this phone belongs to, so that scanning the gym's
    code with the ordinary camera app (which opens a web address and knows
    nothing else) can tell who is checking in.
    """
    response.set_cookie(
        COOKIE, token, max_age=COOKIE_AGE, httponly=True, samesite="Lax", secure=request.is_secure()
    )


def _private(response):
    for header, value in PRIVATE_HEADERS.items():
        response[header] = value
    return response


def _waiting_for_a_review(member):
    """Classes the member came to in the last fortnight and has not reviewed."""
    if not module_services.is_enabled(member.gym, TRAINING_CLASSES):
        return []
    today = timezone.localdate()
    recent = (
        ClassSession.objects.for_gym(member.gym)
        .filter(
            bookings__member=member,
            bookings__cancelled_at__isnull=True,
            cancelled_at__isnull=True,
            held_on__range=(today - timedelta(days=14), today),
        )
        .select_related("class_type", "trainer__staff__person")
        .order_by("-held_on")[:5]
    )
    return [s for s in recent if classes.may_review(member, s)]


def _portal(request, template, member, tab, **extra):
    """Render one page of the member's web app, with the parts every page shares."""
    seen = member.notices_seen_at
    context = {
        "card": services.card_summary(member),
        "member": member,
        "token": member.card_token,
        "tab": tab,
        "unseen": sum(1 for n in services.notices_for(member) if seen is None or n["when"] > seen),
        # Community takes the Offers place in the bar when the member may enter it
        # (decision 0052, option A+D); Offers then becomes a card on Home.
        "community_on": community.member_may_enter(member),
        # The top bar (decision 0055): the gym's logo, and the member's own photo when
        # the gym uses photos and has one; otherwise their initials.
        "top_logo": member_portal.brand_for(member.gym).has_logo,
        "top_photo": member_portal.settings_for(member.gym).photos_on
        and member.id in member_portal.members_with_photos(member.gym, [member.id]),
        **extra,
    }
    response = _private(render(request, template, context))
    _remember(response, request, member.card_token)
    return response


def for_active_members(view):
    """
    Wrap a member-app page that only members use. A member is somebody who has
    paid for anything (a package, a day pass, a massage): decision 0044. Somebody
    who joined and never paid sees their card and a way to pay instead.
    """

    @wraps(view)
    def wrapper(request, token, *args, **kwargs):
        member = _member_for_token(token)
        if members.is_active_member(member) or billing.payments_for(member).exists():
            return view(request, token, *args, **kwargs)
        return _portal(
            request,
            "memberapp/locked.html",
            member,
            "membership",
            gym_name=member.gym.name,
            had_one=members.memberships_for(member).exists()
            or members.ticketbooks_for(member).exists(),
            can_renew=bool(services.renewal_choices(member)),
        )

    return wrapper


@require_GET
def card(request, token):
    """Tab 1, My Membership: who you are, whether you are in, and the QR code."""
    member = _member_for_token(token)
    url = request.build_absolute_uri(reverse("memberapp:card", args=[token]))
    summary = services.card_summary(member)
    rules = member_portal.settings_for(member.gym)
    today = timezone.localdate()
    hour = timezone.localtime().hour
    weeks_in = (today - member.joined_on).days // 7 + 1
    can_renew = bool(services.renewal_choices(member))
    community_on = community.member_may_enter(member)
    return _portal(
        request,
        "memberapp/card.html",
        member,
        "membership",
        qr=services.qr_svg(url),
        photo_on=rules.photos_on,
        has_photo=member_portal.photo_of(member) is not None,
        self_scan=rules.card_scan_on or rules.tablet_scan_on,
        today_visit=attendance.visits_for(member).filter(checked_in_on=today).first(),
        # No point offering a renewal at a gym that sells no memberships.
        renew_on=can_renew and not summary.status.allowed,
        # Renewing early is allowed (the new package starts when this one ends),
        # so the quick action shows whenever the gym sells memberships.
        can_renew=can_renew,
        week=services.week_summary(member, today),
        # With Community in the bar, Offers lives on Home as a card (option A+D).
        glance=social.glance_for_member(member) if community_on else None,
        offers_count=services.offers_count(member, today) if community_on else 0,
        coin_balance=coins.balance(member.person),
        greeting=_("Good morning")
        if hour < 12
        else _("Good afternoon")
        if hour < 18
        else _("Good evening"),
        first_name=member.full_name.split()[0],
        streak=attendance.streak_of(member, today),
        starter_week=weeks_in if weeks_in <= 12 else None,
        invite_on=rules.referral_percent > 0 or rules.friend_percent > 0,
        busy_now=training.busy_now(member.gym, branch=member.branch),
    )


@require_GET
def manifest(request, token):
    """What lets a phone put the member's page on its home screen like an app."""
    member = _member_for_token(token)
    start = reverse("memberapp:card", args=[token])
    data = {
        "name": member.gym.name,
        "short_name": member.gym.name[:12],
        "start_url": start,
        "scope": start,
        "display": "standalone",
        "background_color": "#0e1013",
        "theme_color": "#0e1013",
        "icons": [
            {"src": static("img/portal-icon-192.png"), "sizes": "192x192", "type": "image/png"},
            {"src": static("img/portal-icon-512.png"), "sizes": "512x512", "type": "image/png"},
        ],
    }
    response = JsonResponse(data)
    response["Content-Type"] = "application/manifest+json"
    return _private(response)


@require_GET
def card_api(request, token):
    """GET /api/v1/card/<token>/ : the card as JSON. The first API endpoint."""
    member = _member_for_token(token)
    data = services.card_as_data(services.card_summary(member))
    return _private(JsonResponse(data))


# --- For staff ---------------------------------------------------------------


def _staff_member(request, public_id) -> Member:
    return get_object_or_404(
        Member.objects.for_gym(request.gym).select_related("person"), public_id=public_id
    )


@gym_required(*FRONT_DESK_ROLES)
def card_panel(request, public_id):
    member = _staff_member(request, public_id)
    context = {"member": member, "has_photo": member_portal.photo_of(member) is not None}
    if member.card_token:
        url = request.build_absolute_uri(reverse("memberapp:card", args=[member.card_token]))
        message = _("Your %(gym)s membership card: %(url)s") % {"gym": request.gym.name, "url": url}
        digits = member.person.phone.lstrip("+")
        context |= {
            "card_url": url,
            "qr": services.qr_svg(url, scale=4),
            "whatsapp_url": f"https://wa.me/{digits}?text={quote(message)}",
            "sms_url": f"sms:{member.person.phone}?body={quote(message)}",
        }
    if request.headers.get("HX-Request"):
        return render(request, "memberapp/_card_panel.html", context)
    return render(request, "memberapp/card_panel.html", context)


@gym_required(*FRONT_DESK_ROLES)
@require_POST
def card_link(request, public_id):
    member = _staff_member(request, public_id)
    members.create_card_link(
        by=request.assignment, member=member, renew=request.POST.get("renew") == "yes"
    )
    return redirect("members:member_detail", public_id=member.public_id)


# --- Classes, from the member's own card ------------------------------------
#
# These pages are reached with the card link, so there is no login. The link
# itself is the key, exactly as for the card. Everything that changes data is
# a POST with a CSRF token, and the member can only ever act as themselves.


def _classes_or_404(member) -> None:
    if not module_services.is_enabled(member.gym, TRAINING_CLASSES):
        raise Http404("Classes are not switched on at this gym.")


def _chosen_branch(request, member, branches):
    """
    Which branch's classes to show. The one asked for, else the one the member
    last came to, else where they signed up. They may always switch.
    """
    asked = request.GET.get("branch")
    if asked:
        for branch in branches:
            if str(branch.public_id) == asked:
                return branch
    last = attendance.visits_for(member).first()
    if last is not None:
        return last.branch
    return member.branch


@require_GET
def card_renew(request, token):
    """
    What the member could renew into: the package they are on first, then the
    others the gym sells, each with its price and the days it would cover.

    Nothing is bought here. The member picks one and the next page says what
    it would cost and how to pay for it.
    """
    member = _member_for_token(token)
    offers = services.renewal_choices(member)
    return _portal(
        request,
        "memberapp/renew.html",
        member,
        "profile",
        gym_name=member.gym.name,
        offers=offers,
        status=attendance.assess(member),
    )


@require_GET
def card_renew_confirm(request, token, public_id):
    """
    The one package the member picked: price, what it covers, the days it
    would run, and the number that would be charged.

    Paying is not built yet, so this page says so plainly rather than showing
    a button that does nothing.
    """
    member = _member_for_token(token)
    package = get_object_or_404(
        Package.objects.for_gym(member.gym).filter(is_active=True), public_id=public_id
    )
    offer = services.renewal_for(member, package)
    return _portal(
        request,
        "memberapp/renew_confirm.html",
        member,
        "profile",
        gym_name=member.gym.name,
        offer=offer,
        phone_masked=phone_masked(member.person.phone),
    )


AGE_SKIP = "age_skip"


@require_POST
def age_reminder(request, token):
    """
    The reminder shown above the classes when the member never gave their age.
    Save fills it in; Skip hides it for two weeks. Either way the member goes
    back to the classes, and booking was never blocked.
    """
    member = _member_for_token(token)
    response = redirect("memberapp:card_classes", token=token)
    if request.POST.get("skip"):
        response.set_cookie(AGE_SKIP, "1", max_age=14 * 86400, samesite="Lax")
        return response
    try:
        member_portal.add_age_and_gender(
            member=member,
            gender=request.POST.get("gender", ""),
            date_of_birth=_date_or_none(request.POST.get("date_of_birth")),
        )
        messages.success(request, _("Thank you. Your trainers can now suit classes to you."))
    except members.InvalidDetails as problem:
        text = PROFILE_ERRORS.get((problem.field, problem.reason), "Please check what you typed.")
        messages.error(request, _(text))
    return response


@require_GET
def card_classes(request, token):
    """The week's classes, with the member's own places marked."""
    member = _member_for_token(token)
    _classes_or_404(member)
    today = timezone.localdate()
    branches = list(Branch.objects.for_gym(member.gym).filter(is_active=True))
    chosen = _chosen_branch(request, member, branches)
    sessions = classes.timetable(member.gym, today, days=7, branch=chosen)
    all_rows = services.class_rows(member, sessions)
    days = []
    for offset in range(7):
        day = today + timedelta(days=offset)
        rows = [row for row in all_rows if row["session"].held_on == day]
        if rows:
            days.append({"day": day, "rows": rows})
    return _portal(
        request,
        "memberapp/classes.html",
        member,
        "profile",
        ask_age=member.date_of_birth is None and request.COOKIES.get(AGE_SKIP) != "1",
        genders=Gender.choices,
        card=services.card_summary(member),
        token=token,
        days=days,
        branches=branches,
        branch=chosen,
    )


@require_POST
def card_book(request, token, public_id):
    """Take or give up a place. One button, so it cannot be done twice by mistake."""
    member = _member_for_token(token)
    _classes_or_404(member)
    session = get_object_or_404(
        ClassSession.objects.for_gym(member.gym).select_related("class_type"),
        public_id=public_id,
    )
    try:
        if request.POST.get("give_up"):
            classes.give_up_place(member=member, session=session)
            messages.success(request, _("Your place is given up."))
        else:
            classes.book(member=member, session=session)
            messages.success(
                request,
                _("You have a place in %(name)s.") % {"name": session.class_type.name},
            )
    except classes.ClassFull:
        messages.error(request, _("Sorry, that class is full."))
    except classes.TooLate:
        messages.error(request, _("It is too late to change this one."))
    if request.POST.get("back") == "book":
        return redirect(reverse("memberapp:book", args=[token]) + "?tab=classes")
    return redirect("memberapp:card_classes", token=token)


@require_GET
def card_trainers(request, token):
    """The gym's trainers, with their rating and free hours."""
    member = _member_for_token(token)
    _classes_or_404(member)
    today = timezone.localdate()
    people = []
    for trainer in classes.list_trainers(member.gym):
        average, count = classes.rating(trainer)
        people.append(
            {
                "trainer": trainer,
                "rating": average,
                "count": count,
                "slots": classes.free_slots(trainer, today)[:8]
                if trainer.takes_personal_sessions
                else [],
            }
        )
    return _portal(
        request,
        "memberapp/trainers.html",
        member,
        "profile",
        card=services.card_summary(member),
        token=token,
        people=people,
        mine=classes.personal_sessions_for(member),
    )


@require_POST
def card_book_trainer(request, token, public_id):
    """Book one hour with a chosen trainer."""
    member = _member_for_token(token)
    _classes_or_404(member)
    trainer = get_object_or_404(TrainerProfile.objects.for_gym(member.gym), public_id=public_id)
    slot = request.POST.get("slot", "")
    try:
        held_on, at = slot.split("T")
        day = timezone.datetime.strptime(held_on, "%Y-%m-%d").date()
        hour = timezone.datetime.strptime(at, "%H:%M").time()
    except ValueError:
        messages.error(request, _("Choose an hour first."))
        return redirect("memberapp:card_trainers", token=token)
    try:
        classes.book_trainer(
            member=member,
            trainer=trainer,
            held_on=day,
            at=hour,
            note=request.POST.get("note", ""),
            online=request.POST.get("where") == "online",
        )
    except classes.TooLate:
        messages.error(request, _("Somebody else took that hour. Please pick another."))
    except members.InvalidDetails:
        messages.error(request, _("That trainer is not taking bookings."))
    else:
        messages.success(
            request,
            _("Booked with %(name)s.") % {"name": trainer.full_name},
        )
    return redirect("memberapp:card_trainers", token=token)


@require_POST
def card_cancel_trainer(request, token, public_id):
    member = _member_for_token(token)
    _classes_or_404(member)
    session = get_object_or_404(PersonalSession.objects.for_gym(member.gym), public_id=public_id)
    classes.cancel_personal_session(session=session, member=member)
    messages.success(request, _("Cancelled."))
    return redirect("memberapp:card_trainers", token=token)


@require_POST
def card_review(request, token, public_id):
    """Stars and words about the trainer who took a class the member came to."""
    member = _member_for_token(token)
    _classes_or_404(member)
    session = get_object_or_404(ClassSession.objects.for_gym(member.gym), public_id=public_id)
    try:
        stars = int(request.POST.get("stars", "0"))
    except ValueError:
        stars = 0
    try:
        classes.leave_review(
            member=member, session=session, stars=stars, words=request.POST.get("words", "")
        )
    except members.InvalidDetails:
        messages.error(request, _("That review could not be saved."))
    else:
        messages.success(request, _("Thank you. Everyone at the gym can read it."))
    return redirect("memberapp:card", token=token)


@require_GET
def invite_photo(request, token):
    """The picture the gym chose for its Invite page."""
    member = _member_for_token(token)
    data = member_portal.invite_photo_of(member.gym)
    if data is None:
        raise Http404
    response = HttpResponse(data, content_type="image/jpeg")
    response["Cache-Control"] = "private, max-age=3600"
    return response


@require_GET
def invite(request, token):
    """Tab 3, Invite a friend: a personal link, share buttons, and who joined."""
    member = _member_for_token(token)
    rules = member_portal.settings_for(member.gym)
    context = {
        "percent": rules.referral_percent,
        "friend_percent": rules.friend_percent,
        "has_photo": rules.invite_photo is not None,
        "friends": [],
        "waiting": [],
    }
    if rules.referral_percent > 0 or rules.friend_percent > 0:
        code = member_portal.referral_code_for(member)
        link = request.build_absolute_uri(
            reverse("members:join", args=[member.gym.public_id]) + f"?ref={code}"
        )
        text = _("Join me at %(gym)s: %(link)s") % {"gym": member.gym.name, "link": link}
        context |= {
            "code": code,
            "link": link,
            "text": text,
            "whatsapp": f"https://wa.me/?text={quote(text)}",
            "friends": member_portal.invited_friends(member),
        }
    context["waiting"] = list(member_portal.unused_rewards(member))
    return _portal(request, "memberapp/invite.html", member, "invite", **context)


def _longest_streak_weeks(member, today, goal) -> int:
    """The best streak this member ever had, found by looking at each past week."""
    days = attendance.visit_days(member, today - timedelta(weeks=104))
    best = 0
    for back in range(0, 104):
        end = today - timedelta(weeks=back)
        best = max(best, streaks.compute([d for d in days if d <= end], end, goal).weeks)
    return best


def _achievements(member, *, visits, longest, goals_done, invited):
    """Milestones the member has reached, worked out from what the gym already knows."""
    items = [
        (_("First visit"), visits >= 1),
        (_("10 visits"), visits >= 10),
        (_("50 visits"), visits >= 50),
        (_("100 visits"), visits >= 100),
        (_("Bronze: 4 weeks in a row"), longest >= 4),
        (_("Silver: 12 weeks in a row"), longest >= 12),
        (_("Gold: 26 weeks in a row"), longest >= 26),
        (_("Reached a goal"), goals_done >= 1),
        (_("Brought a friend"), invited >= 1),
        (_("Member for 6 months"), (timezone.localdate() - member.joined_on).days >= 182),
    ]
    return [{"title": t, "earned": e} for t, e in items]


def _birthday_from(data):
    """
    (date or None, the parent's tick or None, a message if the date is wrong).
    Read from the day / month / year fields; an older page may still send
    date_of_birth as one value.
    """
    if any(data.get(name) for name in ("dob_day", "dob_month", "dob_year")):
        form = BirthFields(data)
        form.is_valid()
        cleaned = form.clean_birth(dict(form.cleaned_data))
        if form.errors:
            return None, None, next(iter(form.errors.values()))[0]
        return cleaned["date_of_birth"], cleaned["parent_consent"], ""
    return _date_or_none(data.get("date_of_birth")), None, ""


def _date_or_none(text):
    from django.utils.dateparse import parse_date

    return parse_date(text) if text else None


GOAL_ERRORS = {
    ("text", "required"): "Write your goal first.",
    ("text", "too_many"): "You have 10 goals open. Finish or remove one first.",
    ("goal", "unknown"): "That goal was not found.",
}


@require_http_methods(["GET", "POST"])
def journey(request, token):
    """Tab 4, My Journey: goals, workout history and achievements."""
    member = _member_for_token(token)
    if request.method == "POST":
        action, data = request.POST.get("action", ""), request.POST
        try:
            if action == "add":
                member_portal.add_goal(
                    member=member, text=data.get("text"), target_date=_date_or_none(data.get("by"))
                )
            elif action == "edit":
                member_portal.update_goal(
                    member=member,
                    goal_id=data.get("goal"),
                    text=data.get("text"),
                    target_date=_date_or_none(data.get("by")),
                )
            elif action == "done":
                member_portal.complete_goal(member=member, goal_id=data.get("goal"))
            elif action == "remove":
                member_portal.remove_goal(member=member, goal_id=data.get("goal"))
        except members.InvalidDetails as problem:
            messages.error(
                request, _(GOAL_ERRORS.get((problem.field, problem.reason), "Try again."))
            )
        return redirect("memberapp:journey", token=token)

    today = timezone.localdate()
    goals = list(member_portal.goals_of(member))
    visits = attendance.visits_for(member)
    history = list(visits.select_related("branch")[:15])
    for visit in history:
        visit.what = attendance.activities_of(visit)
    rules = member_portal.settings_for(member.gym)
    classes_on = module_services.is_enabled(member.gym, TRAINING_CLASSES)
    return _portal(
        request,
        "memberapp/journey.html",
        member,
        "progress",
        open_goals=[g for g in goals if g.completed_at is None],
        done_goals=[g for g in goals if g.completed_at is not None],
        history=history,
        classes_done=classes.bookings_for(member)[:5] if classes_on else [],
        trainer_done=classes.personal_sessions_for(member)[:5] if classes_on else [],
        achievements=_achievements(
            member,
            visits=visits.count(),
            longest=_longest_streak_weeks(member, today, rules.streak_visits_per_week),
            goals_done=len([g for g in goals if g.completed_at]),
            invited=Member.objects.filter(gym=member.gym, invited_by=member).count(),
        ),
    )


PROFILE_ERRORS = {
    ("photo", "empty"): "Choose a photo first.",
    ("photo", "not_a_picture"): "That file is not a picture.",
    ("photo", "too_big"): "That photo is too large. Try a smaller one.",
    ("phone", "invalid"): "That phone number is not right.",
    ("phone", "same"): "That is the number we already have.",
    ("emergency_contact_phone", "invalid"): "The emergency phone number is not right.",
    ("date_of_birth", "in_future"): "Your birthday cannot be in the future.",
    ("text", "required"): "Please write a few words.",
    ("text", "too_many"): "You have sent a lot today. Please wait, or see reception.",
}


@require_http_methods(["GET", "POST"])
def profile(request, token):
    """Tab 5, My Profile: your details, messages to the gym, and the rest of the app."""
    member = _member_for_token(token)
    rules = member_portal.settings_for(member.gym)
    if request.method == "POST":
        action, data = request.POST.get("action", ""), request.POST
        try:
            if action == "details":
                # The same birthday fields as joining (decision 0060); empty keeps none.
                born, consent, problem = _birthday_from(data)
                if problem:
                    messages.error(request, problem)
                    return redirect(reverse("memberapp:profile", args=[token]) + "#details")
                member_portal.update_own_details(
                    member=member,
                    gender=data.get("gender", ""),
                    date_of_birth=born,
                    emergency_name=data.get("emergency_name", ""),
                    emergency_phone=data.get("emergency_phone", ""),
                    parent_consent=consent,
                )
                messages.success(request, _("Saved."))
            elif action == "offers":
                member_portal.set_own_offers(member=member, wanted=data.get("offers") == "on")
                messages.success(request, _("Saved."))
            elif action == "phone":
                member_portal.request_phone_change(member=member, new_phone=data.get("phone", ""))
                messages.success(request, _("Sent. Reception will confirm your new number."))
            elif action == "photo":
                upload = request.FILES.get("photo")
                if upload is not None and upload.size > 8 * 1024 * 1024:
                    raise members.InvalidDetails("photo", "too_big")
                member_portal.request_photo_change(
                    member=member, data=upload.read() if upload else b""
                )
                messages.success(
                    request, _("Sent. Reception checks it is you at your next visit, then uses it.")
                )
            elif action == "email":
                _save_email(request, member, data.get("email", ""))
            elif action == "message":
                member_portal.send_support(
                    member=member, kind=data.get("kind", ""), text=data.get("text", "")
                )
                messages.success(request, _("Sent to the gym. Someone will get back to you."))
        except members.InvalidDetails as problem:
            text = PROFILE_ERRORS.get(
                (problem.field, problem.reason), "Please check what you typed."
            )
            messages.error(request, _(text))
        return redirect("memberapp:profile", token=token)

    pending = member.phone_requests.filter(handled_at__isnull=True).first()
    digits = rules.contact_phone.lstrip("+")
    steps = services.profile_steps(member)
    done = sum(1 for step in steps if step.done)
    return _portal(
        request,
        "memberapp/profile.html",
        member,
        "profile",
        member_phone=member.person.phone,
        pending_phone=pending,
        kinds=SupportKind.choices,
        rules=rules,
        whatsapp=f"https://wa.me/{digits}" if digits else "",
        genders=Gender.choices,
        form=BirthFields(
            initial={
                "dob_day": member.date_of_birth.day if member.date_of_birth else None,
                "dob_month": member.date_of_birth.month if member.date_of_birth else None,
                "dob_year": member.date_of_birth.year if member.date_of_birth else None,
                "parent_consent": member.parent_consent,
            }
        ),
        sessions_on=module_services.is_enabled(member.gym, TRAINING_CLASSES),
        steps=steps,
        steps_done=done,
        ring=round(done * 100 / len(steps)),
        email=member.person.email,
        email_confirmed=member.person.email_confirmed,
        email_on=people_email.is_set_up(),
        pending_photo=member_portal.waiting_photo(member),
        photo_on=member_portal.settings_for(member.gym).photos_on,
    )


def _save_email(request, member, address):
    """Store the member's email and, if it is new and email works here, send the link."""
    person = member.person
    try:
        stored = people_email.set_email(person, address)
    except people_email.BadEmail:
        messages.error(request, _("That is not an email address."))
        return
    if not stored:
        messages.success(request, _("Email removed."))
    elif person.email_confirmed:
        messages.success(request, _("Saved."))
    elif not people_email.is_set_up():
        messages.warning(
            request, _("Saved. This server cannot send emails yet, so it is not confirmed.")
        )
    else:
        link = request.build_absolute_uri(
            reverse("memberapp:email_confirm", args=[people_email.confirmation_code(person)])
        )
        if people_email.send_confirmation(person, link):
            messages.success(request, _("Saved. Open the link we emailed you to confirm it."))
        else:
            messages.warning(request, _("Saved, but the email could not be sent. Try later."))


@require_GET
def email_confirm(request, code):
    """The link in the confirmation email. Says only whether it worked."""
    person = people_email.confirm(code)
    return render(request, "memberapp/email_confirmed.html", {"ok": person is not None})


@require_http_methods(["GET", "POST"])
def find_card(request):
    """
    'Send me my card link': type your confirmed email, get your links by email.
    The answer on the page is the same whatever was typed, so the page cannot
    tell anyone who is a member where.
    """
    asked = False
    if request.method == "POST":
        services.send_card_links(
            request.POST.get("email", ""),
            lambda t: request.build_absolute_uri(reverse("memberapp:card", args=[t])),
        )
        asked = True
    return render(
        request,
        "memberapp/find_card.html",
        {"asked": asked, "email_on": people_email.is_set_up()},
    )


@require_POST
def forget_phone(request, token):
    """Take this member off this phone: the cookie that tells the gym's code who they are."""
    _member_for_token(token)
    response = redirect("memberapp:card", token=token)
    response.delete_cookie(COOKIE)
    return response


@require_GET
def notices(request, token):
    """What the gym and the system want the member to know, newest first."""
    member = _member_for_token(token)
    items = services.notices_for(member)
    seen = member.notices_seen_at
    for item in items:
        item["new"] = seen is None or item["when"] > seen
    services.mark_notices_seen(member)
    return _portal(request, "memberapp/notices.html", member, "profile", items=items)


@require_GET
def payments(request, token):
    """Payments: what you owe, how to pay, what you have paid, and your receipts."""
    member = _member_for_token(token)
    summary = services.card_summary(member)
    rules = member_portal.settings_for(member.gym)
    owes = summary.status.owes_rwf
    invoices = [i for i in billing.invoices_for(member) if i.owed_rwf > 0]
    return _portal(
        request,
        "memberapp/payments.html",
        member,
        "profile",
        owes=owes,
        invoices=invoices,
        history=list(billing.payments_for(member)[:30]),
        rewards=list(member_portal.unused_rewards(member)),
        renew_on=bool(services.renewal_choices(member)),
        rules=rules,
        dial=member_portal.dial_link(rules, owes) if owes > 0 else "",
        waiting=list(
            PaymentNotice.objects.filter(gym=member.gym, member=member, handled_at__isnull=True)
        ),
        # Paying from the phone into the gym's own account, once the gym connected it.
        pay_now=bool(mobile_money.ready_providers(member.gym)) and bool(invoices),
        pay_waiting=mobile_money.waiting_for(member).first(),
        phone=member.person.phone,
    )


PAY_PROBLEMS = {
    "provider_not_connected": "This gym does not take payments from that network yet. Pay at "
    "reception, or use the other number.",
    "provider_refused": "The payment could not start. Please try again in a minute.",
    "already_waiting": "Your phone already has a payment waiting: check it.",
    "nothing_owed": "That bill is already paid.",
    "invalid": "Check the phone number.",
}


@require_POST
def pay_now(request, token):
    """Send MTN's or Airtel's payment prompt to the member's phone for their oldest bill."""
    member = _member_for_token(token)
    owed = [i for i in billing.invoices_for(member) if i.owed_rwf > 0]
    if not owed:
        return redirect("memberapp:payments", token=token)
    try:
        mobile_money.ask_member_to_pay(
            member=member, invoice=owed[-1], phone=request.POST.get("phone", "")
        )
    except members.InvalidDetails as problem:
        messages.error(request, _(PAY_PROBLEMS.get(problem.reason, PAY_PROBLEMS["invalid"])))
    return redirect("memberapp:payments", token=token)


@require_GET
def pay_status(request, token):
    """Asked every few seconds by the payments page while a prompt waits on the phone."""
    member = _member_for_token(token)
    pay_request = (
        mobile_money.waiting_for(member).first()
        or member.pay_requests.filter(gym=member.gym).order_by("-created_at").first()
    )
    if pay_request is not None:
        pay_request = mobile_money.check(pay_request)
    return render(
        request, "memberapp/_pay_status.html", {"token": token, "pay_request": pay_request}
    )


@require_POST
def payment_notice(request, token):
    member = _member_for_token(token)
    try:
        member_portal.notice_payment(
            member=member, amount_rwf=request.POST.get("amount"), method=request.POST.get("method")
        )
    except members.InvalidDetails:
        messages.error(request, _("Check the amount and try again."))
    else:
        messages.success(request, _("Thank you. Reception will check and send your receipt."))
    return redirect("memberapp:payments", token=token)


@require_GET
def receipt(request, token, public_id):
    """One receipt, laid out to print or save as a PDF from the browser."""
    member = _member_for_token(token)
    payment = get_object_or_404(billing.payments_for(member), public_id=public_id)
    lines = [
        allocation.invoice
        for allocation in payment.allocations.select_related("invoice").prefetch_related(
            "invoice__lines"
        )
    ]
    return _portal(
        request,
        "memberapp/receipt.html",
        member,
        "profile",
        payment=payment,
        invoices=lines,
    )


@require_GET
def photo(request, token):
    """The member's own photo, on their own page and success screen."""
    member = _member_for_token(token)
    data = member_portal.photo_of(member)
    if data is None or not member_portal.settings_for(member.gym).photos_on:
        raise Http404("No photo.")
    return _private(HttpResponse(data, content_type="image/jpeg"))


@require_GET
def check_in(request, token):
    """Check in: open the camera and read the gym's code."""
    member = _member_for_token(token)
    rules = member_portal.settings_for(member.gym)
    if rules.card_scan_on and rules.tablet_scan_on:
        way = "both"
    elif rules.card_scan_on:
        way = SelfCheckIn.CARD
    elif rules.tablet_scan_on:
        way = SelfCheckIn.TABLET
    else:
        way = SelfCheckIn.OFF
    return _portal(request, "memberapp/check_in.html", member, "membership", way=way)


def _member_from_cookie(request) -> Member | None:
    token = request.COOKIES.get(COOKIE, "")
    gym_id = members.gym_id_for_card(token)
    if gym_id is None:
        return None
    tenant_db.set_current_gym(gym_id)
    return (
        Member.objects.filter(gym_id=gym_id, card_token=token)
        .select_related("person", "gym")
        .first()
    )


def _hue_of_the_day(member) -> int:
    """A colour that changes every day, so yesterday's screenshot is easy to spot."""
    return (timezone.localdate().toordinal() * 47 + member.gym_id * 31) % 360


def _turned_away(member, branch, kind, detail=""):
    """Tell the desk, once, that someone was refused at the door."""
    recent = timezone.now() - timedelta(minutes=2)
    again = ScanProblem.objects.filter(
        gym=member.gym, member=member, kind=kind, created_at__gte=recent
    ).exists()
    if not again:
        frontdesk.record_self_scan_problem(
            gym=member.gym, branch=branch, kind=kind, member=member, detail=detail
        )


def _scan_result(request, member, **context):
    context = {
        "member": member,
        "token": member.card_token,
        "card": services.card_summary(member),
        **context,
    }
    if context.get("visit") is not None:
        context |= {
            "visit_no": attendance.visits_for(member).count(),
            "streak": attendance.streak_of(member),
            "friends_in": training.friends_in_today(member),
            # Where they just came in, which may not be their usual branch.
            "busy_now": training.busy_now(
                member.gym, branch=getattr(context["visit"], "branch", None) or member.branch
            ),
        }
    response = _private(render(request, "memberapp/scan_result.html", context))
    return response


@require_http_methods(["GET", "POST"])
def scan(request, branch_id, code):
    """
    The member scanned the gym's QR code (printed on the wall, or on the door
    tablet). The page that opens asks the phone where it is (if the gym wants
    that) and then posts back to this same address.
    """
    member = _member_from_cookie(request)
    if member is None:
        return _private(render(request, "memberapp/scan_open_link.html", status=200))
    branch = Branch.objects.for_gym(member.gym).filter(public_id=branch_id).first()
    if branch is None:
        raise Http404("No such branch.")
    rules = member_portal.settings_for(member.gym)
    need_location = rules.location_check and rules.gym_latitude is not None
    if request.method == "GET":
        return _private(
            render(
                request,
                "memberapp/scan_go.html",
                {"member": member, "need_location": need_location, "branch": branch},
            )
        )

    def number(name):
        try:
            return float(request.POST.get(name, ""))
        except ValueError:
            return None

    try:
        visit, is_new = attendance.check_in_by_scan(
            member=member,
            branch=branch,
            code=code,
            latitude=number("latitude"),
            longitude=number("longitude"),
        )
    except attendance.SelfCheckInOff:
        return _scan_result(request, member, problem="off")
    except attendance.WrongCode:
        _turned_away(member, branch, ProblemKind.BAD_CODE, "Scanned an old or wrong code")
        return _scan_result(request, member, problem="code")
    except attendance.LocationNeeded:
        return _scan_result(request, member, problem="location")
    except attendance.TooFar as far:
        _turned_away(member, branch, ProblemKind.TOO_FAR, f"{far.metres} m from the gym")
        return _scan_result(request, member, problem="far")
    except attendance.NotAllowedIn as refused:
        kind, _words = frontdesk.STOP_WORDS.get(
            refused.assessment.reason, (ProblemKind.NO_MEMBERSHIP, "")
        )
        _turned_away(member, branch, kind)
        return _scan_result(request, member, problem="not_allowed", why=refused.assessment.reason)
    return _scan_result(
        request,
        member,
        visit=visit,
        is_new=is_new,
        hue=_hue_of_the_day(member),
        photo=member_portal.photo_of(member) is not None
        and member_portal.settings_for(member.gym).photos_on,
    )


@require_GET
def sessions(request, token):
    """Book a session: your classes and trainer sessions, and reviews waiting for you."""
    member = _member_for_token(token)
    return _portal(
        request,
        "memberapp/sessions.html",
        member,
        "profile",
        classes_on=module_services.is_enabled(member.gym, TRAINING_CLASSES),
        my_classes=classes.bookings_for(member)[:5],
        my_trainer_sessions=classes.personal_sessions_for(member)[:5],
        to_review=_waiting_for_a_review(member),
    )


# --- The owner's settings for the members' app --------------------------------

BRAND_ERRORS = {
    ("brand_colour", "invalid"): "Choose a colour from the colour box.",
    (
        "brand_colour",
        "too_light",
    ): "That colour is too light for white writing on it. Choose a darker one.",
    ("logo", "not_a_picture"): "That is not a usable picture. Try another.",
    ("logo", "too_big"): "That picture is too big. Try a smaller one.",
    ("logo", "required"): "Choose a picture first.",
    ("photo", "not_a_picture"): "That is not a usable picture. Try another.",
    ("photo", "too_big"): "That picture is too big. Try a smaller one.",
    ("photo", "required"): "Choose a picture first.",
    ("photo", "too_many"): "You can keep up to 5 photos. Remove one first.",
    ("photo", "unknown"): "That photo is already gone.",
}


DEAL_ERRORS = {
    ("partner", "required"): "Write who the deal is from.",
    ("title", "required"): "Write what members get.",
    ("partner", "too_long"): "The partner's name is too long.",
    ("title", "too_long"): "Keep what members get to 100 letters.",
    ("details", "too_long"): "Keep the details to 300 letters.",
    ("code", "too_long"): "The code can have up to 30 letters.",
    ("valid_until", "in_the_past"): "The last day cannot be in the past.",
    ("deal", "unknown"): "That deal is already gone.",
}


@gym_required(*OWNER_ONLY)
@require_POST
def deal_add(request):
    data = request.POST
    try:
        until = date.fromisoformat(data["valid_until"]) if data.get("valid_until") else None
    except ValueError:
        messages.error(request, _("That date is not usable."))
        return redirect("memberapp:settings")
    try:
        member_portal.create_deal(
            by=request.assignment,
            partner=data.get("partner", ""),
            title=data.get("title", ""),
            details=data.get("details", ""),
            code=data.get("code", ""),
            valid_until=until,
        )
    except members.InvalidDetails as problem:
        messages.error(request, _(DEAL_ERRORS.get((problem.field, problem.reason), "Check it.")))
    else:
        messages.success(request, _("The deal is added. Members with an active membership see it."))
    return redirect("memberapp:settings")


@gym_required(*OWNER_ONLY)
@require_POST
def platform_deal_answer(request, public_id):
    join = request.POST.get("join") == "yes"
    try:
        member_portal.answer_platform_deal(by=request.assignment, public_id=public_id, join=join)
    except members.InvalidDetails as problem:
        messages.error(request, _(DEAL_ERRORS.get((problem.field, problem.reason), "Check it.")))
    else:
        messages.success(
            request,
            _("Joined. Your members see it in their app.") if join else _("Declined."),
        )
    return redirect("memberapp:settings")


@gym_required(*OWNER_ONLY)
@require_POST
def deal_stop(request, public_id):
    try:
        member_portal.stop_deal(by=request.assignment, public_id=public_id)
    except members.InvalidDetails as problem:
        messages.error(request, _(DEAL_ERRORS.get((problem.field, problem.reason), "Check it.")))
    else:
        messages.success(request, _("The deal has been stopped."))
    return redirect("memberapp:settings")


def _brand_done(request, action, ok):
    try:
        action()
    except members.InvalidDetails as problem:
        messages.error(request, _(BRAND_ERRORS.get((problem.field, problem.reason), "Check it.")))
    else:
        messages.success(request, ok)
    return redirect("memberapp:settings")


@gym_required(*OWNER_ONLY)
@require_POST
def brand_colour_save(request):
    colour = "" if "reset" in request.POST else request.POST.get("brand_colour", "")
    return _brand_done(
        request,
        lambda: member_portal.save_brand_colour(by=request.assignment, colour=colour),
        _("Colour saved."),
    )


@gym_required(*OWNER_ONLY)
@require_POST
def brand_logo_save(request):
    if "remove" in request.POST:
        return _brand_done(
            request, lambda: member_portal.remove_logo(by=request.assignment), _("Logo removed.")
        )
    upload = request.FILES.get("logo")
    return _brand_done(
        request,
        lambda: member_portal.save_logo(
            by=request.assignment, data=upload.read() if upload else b""
        ),
        _("Logo saved."),
    )


@gym_required(*OWNER_ONLY)
@require_POST
def gym_photo_add(request):
    upload = request.FILES.get("photo")
    return _brand_done(
        request,
        lambda: member_portal.add_gym_photo(
            by=request.assignment, data=upload.read() if upload else b""
        ),
        _("Photo added."),
    )


@gym_required(*OWNER_ONLY)
@require_POST
def gym_photo_remove(request, public_id):
    return _brand_done(
        request,
        lambda: member_portal.remove_gym_photo(by=request.assignment, public_id=public_id),
        _("Photo removed."),
    )


SETTING_ERRORS = {
    ("referral_percent", "out_of_range"): "The invite discount must be between 0 and 100.",
    ("friend_percent", "out_of_range"): "The friend discount must be between 0 and 100.",
    ("streak_reward_percent", "out_of_range"): "The streak discount must be between 0 and 100.",
    ("streak_reward_weeks", "out_of_range"): "The streak reward needs at least 1 week.",
    ("streak_visits_per_week", "out_of_range"): "A week counts after 1 to 7 visits.",
    ("radius_metres", "out_of_range"): "The distance must be between 50 and 2000 metres.",
    ("gym_latitude", "both_needed"): "Give both the latitude and the longitude, or neither.",
    ("momo_dial", "invalid"): "The dial string can only hold digits, * and #, and {amount}.",
    ("airtel_dial", "invalid"): "The dial string can only hold digits, * and #, and {amount}.",
    ("site_slug", "invalid"): "The short address needs 3 to 40 small letters, digits or hyphens.",
    ("site_slug", "reserved"): "That short address is kept for the system. Please pick another.",
    ("site_slug", "taken"): "Another gym already uses that short address. Please pick another.",
    ("district", "invalid"): "Pick one of the districts in the list.",
    ("site_slug", "needed_to_switch_on"): "Pick a short address before switching the page on.",
}


@gym_required(*OWNER_ONLY)
def settings(request):
    rules = member_portal.settings_for(request.gym)
    if request.method == "POST":
        data = request.POST
        try:
            member_portal.update_settings(
                by=request.assignment,
                card_scan_on=data.get("card_scan_on") == "on",
                tablet_scan_on=data.get("tablet_scan_on") == "on",
                location_check=data.get("location_check") == "on",
                photos_on=data.get("photos_on") == "on",
                radius_metres=data.get("radius_metres", rules.radius_metres),
                gym_latitude=data.get("gym_latitude", ""),
                gym_longitude=data.get("gym_longitude", ""),
                streak_visits_per_week=data.get("streak_visits_per_week", 1),
                streak_reward_percent=data.get("streak_reward_percent", 0),
                streak_reward_weeks=data.get("streak_reward_weeks", 4),
                referral_percent=data.get("referral_percent", 0),
                friend_percent=data.get("friend_percent", rules.friend_percent),
                contact_phone=data.get("contact_phone", ""),
                opening_hours=data.get("opening_hours", ""),
                momo_code=data.get("momo_code", ""),
                momo_dial=data.get("momo_dial", ""),
                airtel_dial=data.get("airtel_dial", ""),
                terms_text=data.get("terms_text", rules.terms_text),
                site_slug=data.get("site_slug", ""),
                about_text=data.get("about_text", ""),
                street_address=data.get("street_address", ""),
                district=data.get("district", ""),
                site_on=data.get("site_on") == "on",
            )
        except members.InvalidDetails as problem:
            text = SETTING_ERRORS.get(
                (problem.field, problem.reason), _("Please check the numbers you typed.")
            )
            messages.error(request, _(text))
        else:
            messages.success(request, _("Saved."))
            return redirect("memberapp:settings")
        rules = member_portal.settings_for(request.gym)
    branches = Branch.objects.for_gym(request.gym).filter(is_active=True)
    return render(
        request,
        "memberapp/settings.html",
        {
            "rules": rules,
            "gym": request.gym,
            "brand": member_portal.brand_for(request.gym),
            "deals": member_portal.deals_for_owner(request.gym),
            "platform_deals": member_portal.platform_deals_for_owner(request.gym),
            "max_photos": member_portal.MAX_GYM_PHOTOS,
            "branches": branches,
            "districts": DISTRICTS,
            "notes": member_portal.announcements(request.gym),
        },
    )


@gym_required(*OWNER_ONLY)
@require_POST
def new_print_code(request):
    member_portal.new_print_code(by=request.assignment)
    messages.success(request, _("Done. Print the new cards: the old ones no longer work."))
    return redirect("memberapp:settings")


@gym_required(*OWNER_ONLY)
def wall_card(request, branch_id):
    """The page the owner prints and sticks on the wall."""
    branch = get_object_or_404(Branch.objects.for_gym(request.gym), public_id=branch_id)
    link = request.build_absolute_uri(
        reverse("memberapp:scan", args=[branch.public_id, attendance.printed_code(branch)])
    )
    return render(
        request,
        "memberapp/wall_card.html",
        {"branch": branch, "qr": services.qr_svg(link, scale=10)},
    )


# --- Member photos, taken by staff -------------------------------------------


@gym_required(*OWNER_ONLY)
@require_POST
def invite_photo_upload(request):
    upload = request.FILES.get("photo")
    try:
        member_portal.save_invite_photo(
            by=request.assignment, data=upload.read() if upload else b""
        )
    except members.InvalidDetails:
        messages.error(request, _("That is not a usable picture. Try another."))
    else:
        messages.success(request, _("Picture saved."))
    return redirect("memberapp:settings")


@gym_required(*FRONT_DESK_ROLES)
@require_POST
def photo_upload(request, public_id):
    member = _staff_member(request, public_id)
    upload = request.FILES.get("photo")
    try:
        member_portal.save_photo(
            by=request.assignment, member=member, data=upload.read() if upload else b""
        )
    except members.InvalidDetails:
        messages.error(request, _("That is not a usable picture. Try another."))
    else:
        messages.success(request, _("Photo saved."))
    return redirect("members:member_detail", public_id=member.public_id)


@gym_required(*FRONT_DESK_ROLES)
@require_POST
def request_done(request, kind, public_id):
    """The desk dealt with something a member sent."""
    models = {
        "message": SupportMessage,
        "payment": PaymentNotice,
        "phone": PhoneChangeRequest,
        "photo": PhotoChangeRequest,
    }
    if kind not in models:
        raise Http404("Unknown.")
    row = get_object_or_404(models[kind].objects.for_gym(request.gym), public_id=public_id)
    try:
        if kind == "message":
            member_portal.finish_message(by=request.assignment, message=row)
        elif kind == "payment":
            member_portal.finish_payment_notice(by=request.assignment, notice=row)
        elif kind == "photo":
            member_portal.answer_photo_change(
                by=request.assignment, request=row, accept=request.POST.get("answer") == "accept"
            )
        else:
            member_portal.answer_phone_change(
                by=request.assignment, request=row, accept=request.POST.get("answer") == "accept"
            )
    except members.InvalidDetails as problem:
        if (problem.field, problem.reason) == ("phone", "duplicate"):
            messages.error(request, _("Another member already has that phone number."))
        else:
            messages.error(request, _("That was already dealt with, or the number is not valid."))
    return redirect("frontdesk:desk")


@gym_required(*MANAGER_ROLES)
@require_POST
def announce(request):
    try:
        member_portal.post_announcement(by=request.assignment, text=request.POST.get("text", ""))
    except members.InvalidDetails:
        messages.error(request, _("Write the announcement first."))
    else:
        messages.success(request, _("Posted. Members see it in their notices."))
    return redirect("memberapp:settings")


@gym_required(*MANAGER_ROLES)
@require_POST
def unannounce(request, announcement_id):
    note = get_object_or_404(Announcement.objects.for_gym(request.gym), pk=announcement_id)
    member_portal.remove_announcement(by=request.assignment, announcement=note)
    return redirect("memberapp:settings")
