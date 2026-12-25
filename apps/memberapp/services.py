"""
The member's card: one summary used by both the card page and the API.

Both read through the same function, which is how the plan's "API-ready"
promise is tested: a future React or React Native member app would call the
same thing.
"""

from dataclasses import dataclass
from datetime import date, timedelta

import segno
from django.core.cache import cache
from django.http import Http404
from django.utils import timezone

from apps.attendance import services as attendance
from apps.billing import services as billing
from apps.classes import services as classes_services
from apps.core.templatetags.phones import phone_masked
from apps.gyms.models import Gym
from apps.members import portal as member_portal
from apps.members import services as members
from apps.members.durations import end_date_for
from apps.members.models import Member, MemberPhoto, PackageKind
from apps.modules import services as module_services
from apps.modules.catalog import TRAINING_CLASSES
from apps.people import email as people_email
from apps.training import services as training


@dataclass
class CardSummary:
    member: Member
    gym_name: str
    phone_masked: str
    status: attendance.Assessment
    receipts: list
    payments_on: bool


def card_summary(member: Member) -> CardSummary:
    payments_on = billing.payments_enabled(member.gym)
    receipts = list(billing.payments_for(member)[:5]) if payments_on else []
    return CardSummary(
        member=member,
        gym_name=member.gym.name,
        phone_masked=phone_masked(member.person.phone),
        status=attendance.assess(member),
        receipts=receipts,
        payments_on=payments_on,
    )


@dataclass
class WeekSummary:
    """This week so far, Monday to today: what the Home tab shows under the card."""

    workouts: int
    minutes: int
    classes: int | None  # None when the gym has classes switched off
    visits: int  # days with a check-in
    visits_goal: int  # the gym's own "visits a week" for a streak

    @property
    def visits_left(self) -> int:
        return max(self.visits_goal - self.visits, 0)


def week_summary(member: Member, today: date | None = None) -> WeekSummary:
    today = today or timezone.localdate()
    monday = today - timedelta(days=today.weekday())
    workouts, workout_minutes = training.workouts_since(member, monday)
    activity_minutes = training.activity_totals(member, monday)["minutes"]
    classes = (
        classes_services.classes_attended_since(member, monday)
        if module_services.is_enabled(member.gym, TRAINING_CLASSES)
        else None
    )
    return WeekSummary(
        workouts=workouts,
        minutes=workout_minutes + activity_minutes,
        classes=classes,
        visits=len(set(attendance.visit_days(member, monday))),
        visits_goal=member_portal.settings_for(member.gym).streak_visits_per_week,
    )


def card_as_data(summary: CardSummary) -> dict:
    """The card as plain data, for the API. Same facts as the page."""
    status = summary.status
    membership = status.membership
    return {
        "gym": summary.gym_name,
        "member": {"name": summary.member.full_name, "phone": summary.phone_masked},
        "allowed_in_today": status.allowed,
        "reason": status.reason or None,
        "membership": None
        if membership is None
        else {
            "package": membership.package_name,
            "start_date": membership.start_date.isoformat(),
            "end_date": membership.end_date.isoformat(),
            "frozen_until": status.frozen_until.isoformat() if status.frozen_until else None,
        },
        "days_left": status.days_left if status.allowed else 0,
        "owes_rwf": status.owes_rwf,
        "receipts": [
            {
                "number": p.display_number,
                "date": p.received_on.isoformat(),
                "amount_rwf": p.amount_rwf,
                "method": p.get_method_display(),
                "reversed": p.is_reversed,
            }
            for p in summary.receipts
        ],
    }


# --- Renewing, from the member's own card -----------------------------------


@dataclass
class Renewal:
    """
    One thing the member could renew into: a package, what it costs, what it
    covers, and the days it would run.

    Nothing here is written down. It is an offer on a screen until the member
    pays, and paying is not built yet.
    """

    package: object
    price_rwf: int
    start: date
    end: date
    services: list[str]
    is_current: bool


def renewal_choices(member: Member) -> list[Renewal]:
    """
    What this member could renew into, the one they are already on first.

    Only memberships are offered: a book of visits is a different purchase,
    not a renewal, and buying one is still done at the desk.
    """
    on_now = members.current_membership(member) or members.last_membership(member)
    on_now_id = on_now.package_id if on_now else None
    start = members.next_start_date(member)

    offers = []
    for package in members.packages_on_sale(member.gym):
        if package.kind != PackageKind.TIME or not package.expires:
            continue
        offers.append(
            Renewal(
                package=package,
                price_rwf=package.price_rwf,
                start=start,
                end=end_date_for(start, package.duration_count, package.duration_unit),
                services=[service.name for service in package.included_services.all()],
                is_current=package.pk == on_now_id,
            )
        )
    offers.sort(key=lambda offer: (not offer.is_current, offer.price_rwf))
    return offers


def renewal_for(member: Member, package) -> Renewal:
    """The one offer the member picked, worked out the same way as the list."""
    for offer in renewal_choices(member):
        if offer.package.pk == package.pk:
            return offer
    raise Http404("That package is not on sale.")


def qr_svg(text: str, scale: int = 6) -> str:
    """A QR code as an SVG drawing, to place straight into a page."""
    return segno.make(text, error="m").svg_inline(
        scale=scale, dark="#10201a", light="#ffffff", omitsize=True
    )


# --- Notices ----------------------------------------------------------------
#
# There is nothing stored for most notices: they are worked out from what the
# gym already knows each time the member looks. Text messages and phone
# pop-ups are not connected, so nothing is sent; the member sees these when
# they open their app.


def notices_for(member: Member) -> list[dict]:
    """What the member should know, newest first. Each is {"text", "when", "kind"}."""
    from datetime import datetime, time, timedelta

    from django.utils import timezone

    from apps.classes import services as classes
    from apps.members import portal

    now = timezone.now()
    today = timezone.localdate()
    items: list[dict] = []

    def add(kind, text, when):
        if not isinstance(when, datetime):
            when = timezone.make_aware(datetime.combine(when, time(8, 0)))
        items.append({"kind": kind, "text": text, "when": when})

    for note in portal.announcements(member.gym):
        add("announcement", note.text, note.created_at)

    status = attendance.assess(member)
    if status.membership is not None:
        end = status.membership.end_date
        if status.allowed and status.expiring_soon:
            add("expiry", f"Your membership ends on {end:%d %b}. Renew to keep coming.", now)
        elif status.reason == "expired":
            add("expiry", f"Your membership ended on {end:%d %b}.", end)
    if status.owes_rwf > 0:
        add("payment", f"You still owe {status.owes_rwf:,} RWF.", now - timedelta(minutes=1))

    for payment in billing.payments_for(member).filter(received_on__gte=today - timedelta(days=30)):
        add(
            "payment",
            f"Payment of {payment.amount_rwf:,} RWF received ({payment.display_number}).",
            payment.created_at,
        )
    for reward in portal.unused_rewards(member):
        what = "a friend you invited paid" if reward.kind == "invite" else "your streak"
        add("reward", f"You earned {reward.percent}% off one month: {what}.", reward.earned_on)

    streak = attendance.streak_of(member, today)
    if streak.weeks and streak.weeks % 4 == 0 and streak.this_week >= streak.goal:
        add("streak", f"{streak.weeks} weeks in a row. Keep it going!", now - timedelta(minutes=2))

    visit = attendance.visits_for(member).filter(checked_in_on=today).first()
    if visit:
        add("visit", f"You checked in today at {visit.checked_in_at:%H:%M}.", visit.checked_in_at)

    soon = today + timedelta(days=2)
    for booking in classes.bookings_for(member)[:10]:
        s = booking.session
        if today <= s.held_on <= soon:
            when = f"{s.held_on:%a %d %b} at {s.starts_at:%H:%M}"
            add("booking", f"Reminder: {s.class_type.name}, {when}.", booking.booked_at)
    for booked in classes.personal_sessions_for(member)[:10]:
        if today <= booked.held_on <= soon:
            when = f"{booked.held_on:%a %d %b} at {booked.starts_at:%H:%M}"
            add(
                "booking",
                f"Reminder: your session with {booked.trainer.full_name}, {when}.",
                booked.booked_at,
            )

    items.sort(key=lambda item: item["when"], reverse=True)
    return items


def mark_notices_seen(member) -> None:
    """Remember that the member has just looked at their notices."""
    member.notices_seen_at = timezone.now()
    member.save(update_fields=["notices_seen_at"])


def public_timetable(gym, days: int = 7) -> list[dict]:
    """
    The classes anybody can see on the gym's public page: the next `days` days, without
    the called-off ones, the ones no longer taught and the ones already closed for booking.
    Only the class, the day, the time and the places left: no coach, no member.
    """
    from datetime import timedelta

    from django.utils import timezone

    from apps.classes import services as classes

    held = classes.held_counts(gym)
    closes = timezone.now() + timedelta(minutes=classes.CLOSES_MINUTES)
    rows = []
    sessions = classes.timetable(gym, timezone.localdate(), days=days).order_by(
        "held_on", "starts_at"
    )
    for session in sessions:
        if session.is_cancelled or not session.class_type.is_active:
            continue
        if classes.starts(session) <= closes:
            continue
        price = session.class_type.service
        rows.append(
            {
                "session": session,
                "left": max(0, session.places - session.taken - held.get(session.public_id, 0)),
                "price": price if price and price.is_active and price.price_rwf else None,
            }
        )
    return rows


def class_rows(member: Member, sessions) -> list[dict]:
    """
    Classes as a member sees them: whether they have a place, how many places
    are left, and whether it has already started. Cancelled classes are left out.
    """
    mine = {b.session_id for b in classes_services.bookings_for(member)}
    now = timezone.now()
    return [
        {
            "session": s,
            "booked": s.id in mine,
            "left": max(0, s.places - s.taken),
            "past": classes_services.starts(s) <= now,
        }
        for s in sessions
        if not s.is_cancelled
    ]


def upcoming_classes(member: Member, today: date | None = None, limit: int = 6) -> list[dict]:
    """The next classes that have not started yet, soonest first, for the Book tab."""
    today = today or timezone.localdate()
    sessions = classes_services.timetable(member.gym, today, days=7).order_by(
        "held_on", "starts_at"
    )
    return [row for row in class_rows(member, sessions) if not row["past"]][:limit]


def promotions_for_member(member: Member, today: date | None = None) -> list[dict]:
    """
    The gym's running promotions this member could use: new-joiner offers only
    for someone who has never bought here. Each with the packages it covers
    (empty: every package) and its last day. The desk takes it off at payment.
    """
    new_joiner = members.is_new_joiner(member)
    on_sale = {p.pk: p for p in members.packages_on_sale(member.gym)}
    out = []
    for promo, ids in members.running_promotions(member.gym, today):
        if promo.new_joiners_only and not new_joiner:
            continue
        covered = [on_sale[i] for i in ids if i in on_sale]
        if ids and not covered:
            continue  # its packages are no longer sold
        out.append({"promotion": promo, "packages": covered})
    return out


def offers_count(member: Member, today: date | None = None) -> int:
    """How many offers the member can use now: promotions, partner deals, rewards."""
    return (
        len(promotions_for_member(member, today))
        + len(member_portal.deals_for_member(member))
        + len(list(member_portal.unused_rewards(member)))
    )


# --- "Send me my card link" by email (decision 0053) ------------------------

# A public form must not become a way to flood someone's inbox.
CARD_LINK_EMAILS_PER_HOUR = 3


def send_card_links(address: str, link_for) -> bool:
    """
    Email every card link of the people whose confirmed email is `address`.
    `link_for(token)` makes the full web address. Returns whether an email went
    out; the page says the same thing either way, so it cannot be used to find
    out who has an account.
    """
    key = "card-link-email:" + (address or "").strip().lower()
    sent_lately = cache.get(key, 0)
    if sent_lately >= CARD_LINK_EMAILS_PER_HOUR:
        return False
    sent = False
    for person in people_email.people_with_confirmed(address):
        cards = members.cards_for_person(person)
        if not cards:
            continue
        names = dict(Gym.objects.filter(pk__in=[g for g, _ in cards]).values_list("pk", "name"))
        lines = "\n".join(f"{names.get(g, 'Your gym')}: {link_for(t)}" for g, t in cards)
        sent = (
            people_email.send(
                person.email,
                "Your member card link",
                f"Hello {person.full_name},\n\nHere is the link to your member card:\n\n"
                f"{lines}\n\nKeep it to yourself: whoever has the link can open your card. "
                "If you did not ask for this, you can ignore this email.",
            )
            or sent
        )
    cache.set(key, sent_lately + 1, 3600)
    return sent


# --- How complete the member's profile is (the ring on My profile) ----------


@dataclass(frozen=True)
class ProfileStep:
    label: str
    done: bool
    hint: str


def profile_steps(member: Member) -> list[ProfileStep]:
    """The five things that make a profile complete. Email is optional, so it is one step."""
    has_photo = MemberPhoto.objects.for_gym(member.gym).filter(member=member).exists()
    return [
        ProfileStep(
            "Photo",
            has_photo,
            "Send one below; reception checks it is you."
            if member_portal.settings_for(member.gym).photos_on
            else "Reception takes it at the desk.",
        ),
        ProfileStep("Gender", bool(member.gender), "Choose it below."),
        ProfileStep("Birthday", member.date_of_birth is not None, "We will celebrate it with you."),
        ProfileStep(
            "Emergency contact",
            bool(member.emergency_contact_name and member.emergency_contact_phone),
            "Someone to call if you are hurt.",
        ),
        ProfileStep(
            "Confirmed email", member.person.email_confirmed, "To get your card link back."
        ),
    ]
