"""
The member's card: one summary used by both the card page and the API.

Both read through the same function, which is how the plan's "API-ready"
promise is tested: a future React or React Native member app would call the
same thing.
"""

from dataclasses import dataclass
from datetime import date

import segno
from django.http import Http404

from apps.attendance import services as attendance
from apps.billing import services as billing
from apps.core.templatetags.phones import phone_masked
from apps.members import services as members
from apps.members.durations import end_date_for
from apps.members.models import Member, PackageKind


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
