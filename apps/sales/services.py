"""
People who asked about the gym. Decision 0065.

- Anybody can leave a name and a phone number on the gym's page ("Got a
  question? Want a look around?"). That is all; nothing else is asked.
- They appear at the top of the desk's "Reach out today" list with WhatsApp and
  Call, like everybody else the desk follows up.
- Somebody who later joins with the same phone number is marked "Joined" by
  itself.
- The lead list comes with Standard; notes on each person and the
  asked → visited → joined figures (the full follow-up) with Premium.
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from urllib.parse import quote

from django.db import transaction
from django.utils import timezone

from apps.audit import services as audit
from apps.gyms.models import Gym, StaffAssignment
from apps.gyms.permissions import FRONT_DESK_ROLES, require_role
from apps.members.models import Member
from apps.members.services import InvalidDetails
from apps.modules import plans
from apps.modules import services as module_services
from apps.modules.catalog import SALES_GROWTH
from apps.people.phones import InvalidPhoneNumber, normalize_phone
from apps.sales.models import Lead, LeadNote, LeadSource, LeadStatus

VISIT_WITHIN_DAYS = 30
OPEN = (LeadStatus.NEW, LeadStatus.CONTACTED, LeadStatus.VISITED)


def takes_leads(gym: Gym) -> bool:
    """Is Sales and Growth on, and does the plan include the list (Standard and up)?"""
    return module_services.is_enabled(gym, SALES_GROWTH) and plans.has_feature(gym, plans.LEAD_LIST)


def full_follow_up(gym: Gym) -> bool:
    return plans.has_feature(gym, plans.CRM)


def _clean(full_name: str, phone: str, visit_on, interest: str, today: date):
    full_name = " ".join((full_name or "").split())[:150]
    if len(full_name) < 2:
        raise InvalidDetails("full_name", "required")
    try:
        phone = normalize_phone(phone)
    except InvalidPhoneNumber:
        raise InvalidDetails("phone", "invalid") from None
    if visit_on is not None and not today <= visit_on <= today + timedelta(VISIT_WITHIN_DAYS):
        raise InvalidDetails("visit_on", "out_of_range")
    return full_name, phone, visit_on, " ".join((interest or "").split())[:200]


@transaction.atomic
def ask_for_visit(
    *, gym: Gym, full_name: str, phone: str, visit_on: date | None = None, interest: str = ""
) -> Lead:
    """
    From the gym's public page. Asking twice with the same number updates the
    first ask instead of making a second one.
    """
    if not takes_leads(gym):
        raise InvalidDetails("gym", "not_taking_leads")
    today = timezone.localdate()
    full_name, phone, visit_on, interest = _clean(full_name, phone, visit_on, interest, today)
    lead = Lead.objects.for_gym(gym).filter(phone=phone, status__in=OPEN).first()
    if lead is None:
        return Lead.objects.create(
            gym=gym, full_name=full_name, phone=phone, visit_on=visit_on, interest=interest
        )
    lead.full_name, lead.visit_on = full_name, visit_on or lead.visit_on
    lead.interest = interest or lead.interest
    lead.status = LeadStatus.NEW
    lead.save()
    return lead


def add_at_desk(
    *, by: StaffAssignment, full_name: str, phone: str, visit_on=None, interest: str = ""
) -> Lead:
    """Somebody asked in person or by phone; the desk writes it down to follow up."""
    require_role(by, FRONT_DESK_ROLES)
    if not takes_leads(by.gym):
        raise InvalidDetails("gym", "not_taking_leads")
    today = timezone.localdate()
    full_name, phone, visit_on, interest = _clean(full_name, phone, visit_on, interest, today)
    lead = Lead.objects.create(
        gym=by.gym,
        full_name=full_name,
        phone=phone,
        visit_on=visit_on,
        interest=interest,
        source=LeadSource.DESK,
    )
    audit.record(
        action="lead.added",
        summary=f"{full_name} asked about the gym",
        gym=by.gym,
        actor=by.person,
        target=lead,
    )
    return lead


def mark_joined(gym: Gym) -> int:
    """Open leads whose number now belongs to a member of this gym have joined."""
    phones = list(Lead.objects.for_gym(gym).filter(status__in=OPEN).values_list("phone", flat=True))
    if not phones:
        return 0
    joined = set(
        Member.objects.for_gym(gym)
        .filter(person__phone__in=phones)
        .values_list("person__phone", flat=True)
    )
    if not joined:
        return 0
    return (
        Lead.objects.for_gym(gym)
        .filter(status__in=OPEN, phone__in=joined)
        .update(status=LeadStatus.JOINED, updated_at=timezone.now())
    )


def _start_of(day: date):
    return timezone.make_aware(datetime.combine(day, datetime.min.time()))


@dataclass(frozen=True)
class LeadToReach:
    lead: Lead
    detail: str
    message: str

    @property
    def whatsapp_url(self) -> str:
        return f"https://wa.me/{self.lead.phone.lstrip('+')}?text={quote(self.message)}"

    @property
    def call_url(self) -> str:
        return f"tel:{self.lead.phone}"


def to_reach(gym: Gym, today: date) -> list[LeadToReach]:
    """New asks not yet reached, oldest first, for the top of the desk's list."""
    if not takes_leads(gym):
        return []
    mark_joined(gym)
    out = []
    for lead in Lead.objects.for_gym(gym).filter(status=LeadStatus.NEW).order_by("created_at"):
        first = lead.full_name.split()[0]
        when = f" on {lead.visit_on:%a %d %b}" if lead.visit_on else ""
        detail = (f"coming{when}" if lead.visit_on else "left their number") + (
            f" · {lead.interest}" if lead.interest else ""
        )
        message = (
            f"Muraho {first}, thank you for your interest in {gym.name}! "
            + (
                f"We look forward to seeing you{when}. "
                if lead.visit_on
                else "Come and walk around with us whenever it suits you. "
            )
            + "Any question, just reply here."
        )
        out.append(LeadToReach(lead, detail, message))
    return out


@transaction.atomic
def reached(*, by: StaffAssignment, lead: Lead) -> Lead:
    """The desk messaged or called them."""
    require_role(by, FRONT_DESK_ROLES)
    if lead.gym_id != by.gym_id:
        raise InvalidDetails("lead", "invalid")
    lead.contacted_at = timezone.now()
    if lead.status == LeadStatus.NEW:
        lead.status = LeadStatus.CONTACTED
    lead.save(update_fields=["contacted_at", "status", "updated_at"])
    return lead


def set_status(*, by: StaffAssignment, lead: Lead, status: str) -> Lead:
    require_role(by, FRONT_DESK_ROLES)
    if lead.gym_id != by.gym_id or status not in LeadStatus.values:
        raise InvalidDetails("status", "invalid")
    lead.status = status
    lead.save(update_fields=["status", "updated_at"])
    return lead


def add_note(*, by: StaffAssignment, lead: Lead, text: str) -> LeadNote:
    """A line about the follow-up. Premium."""
    require_role(by, FRONT_DESK_ROLES)
    if not full_follow_up(by.gym):
        raise InvalidDetails("note", "premium")
    if lead.gym_id != by.gym_id:
        raise InvalidDetails("lead", "invalid")
    text = " ".join((text or "").split())[:500]
    if not text:
        raise InvalidDetails("note", "required")
    return LeadNote.objects.create(gym=by.gym, lead=lead, text=text, by=by.person)


def leads(gym: Gym, show: str = "open"):
    mark_joined(gym)
    rows = Lead.objects.for_gym(gym).prefetch_related("notes__by")
    if show == "open":
        return rows.filter(status__in=OPEN)
    if show in LeadStatus.values:
        return rows.filter(status=show)
    return rows


@dataclass(frozen=True)
class Funnel:
    asked: int
    reached: int
    visited: int
    joined: int

    @property
    def joined_percent(self) -> int:
        return round(100 * self.joined / self.asked) if self.asked else 0


def funnel(gym: Gym, start: date, end: date) -> Funnel:
    """Of the people who asked between two days: how many were reached, came, joined."""
    mark_joined(gym)
    rows = Lead.objects.for_gym(gym).filter(
        created_at__gte=_start_of(start), created_at__lt=_start_of(end + timedelta(days=1))
    )
    statuses = list(rows.values_list("status", flat=True))
    joined = statuses.count(LeadStatus.JOINED)
    visited = joined + statuses.count(LeadStatus.VISITED)
    reached = visited + statuses.count(LeadStatus.CONTACTED) + statuses.count(LeadStatus.LOST)
    return Funnel(len(statuses), reached, visited, joined)
