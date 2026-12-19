"""Helpers for the community tests: gyms with Community on, paid members, coaches."""

import uuid
from datetime import date

from django.urls import reverse
from django.utils import timezone

from apps.billing import services as billing
from apps.billing.services import PaymentInput
from apps.gyms.models import Role
from apps.members import services as member_services
from apps.members.models import Package
from apps.members.services import MemberDetails
from apps.modules import services as module_services
from apps.modules.catalog import ATTENDANCE_ACCESS, COMMUNITY, PAYMENTS_FINANCE

ADULT = date(1990, 5, 1)
TEEN = date(timezone.localdate().year - 15, 6, 1)


def community_gym(make_gym, name="Alpha Fitness", phone="0788000001", community=True):
    staff = make_gym(name, phone, f"Owner of {name}")
    for code in (PAYMENTS_FINANCE, ATTENDANCE_ACCESS, *((COMMUNITY,) if community else ())):
        module_services.enable_module(gym=staff.gym, code=code)
    return staff


def monthly(staff) -> Package:
    package = Package.objects.for_gym(staff.gym).first()
    if package is not None:
        return package
    gym_service = member_services.create_service(by=staff.assignment, name="Gym", price_rwf=5000)
    return member_services.create_package(
        by=staff.assignment,
        name="Gym, monthly",
        price_rwf=35000,
        services=[gym_service],
        duration_count=1,
        duration_unit="month",
    )


def member_of(staff, phone, name="Grace Kamanzi", born=ADULT, consent=False, paid=True):
    member = member_services.register_member(
        by=staff.assignment,
        phone=phone,
        details=MemberDetails(full_name=name, date_of_birth=born, parent_consent=consent),
    )
    if paid:
        billing.sell_package(
            by=staff.assignment,
            member=member,
            package=monthly(staff),
            start_date=timezone.localdate(),
            idempotency_key=uuid.uuid4(),
            payment=PaymentInput(method="cash", amount_rwf=None, reference=""),
        )
    return member


def coach_of(add_staff, staff, phone, name="Coach Eric"):
    return add_staff(staff.gym, phone, Role.TRAINER, name=name)


def url(name, member, *args):
    return reverse(f"community:m_{name}", args=[member.card_token, *args])


def into_community(client, member, username):
    """Open Community from a member's card and pick a username, like the real first visit."""
    client.get(url("home", member))
    return client.post(url("welcome", member), {"username": username})


def make_crew(founder, friend, name="Friends"):
    """`founder` starts a crew and `friend` joins it (accepting the invitation if needed)."""
    from apps.community import social

    crew = social.create_crew(founder, name)
    social.invite(founder, crew, friend)
    if not social.is_in(crew, friend):
        social.accept_invite(friend, crew)
    return crew


def invite_to_new_crew(founder, other, name="Friends"):
    """`founder` starts a crew and invites `other`, who has not answered yet."""
    from apps.community import social

    crew = social.create_crew(founder, name)
    social.invite(founder, crew, other)
    return crew
