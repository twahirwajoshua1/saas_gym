"""People who asked about the gym: Book a visit, the desk's list, the follow-up. Decision 0065."""

from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.frontdesk import services as desk
from apps.gyms import plans as gym_plans
from apps.gyms.models import Plan, Role
from apps.members import portal
from apps.members import services as member_services
from apps.members.services import InvalidDetails, MemberDetails
from apps.modules import services as module_services
from apps.modules.catalog import ATTENDANCE_ACCESS, PAYMENTS_FINANCE, SALES_GROWTH
from apps.sales import services
from apps.sales.models import Lead, LeadStatus

pytestmark = pytest.mark.django_db


@pytest.fixture
def owner(make_gym):
    staff = make_gym("Alpha Fitness", "0788000001", "Aline Uwase")
    module_services.enable_module(gym=staff.gym, code=PAYMENTS_FINANCE)
    module_services.enable_module(gym=staff.gym, code=SALES_GROWTH)
    portal.update_settings(by=staff.assignment, site_slug="alpha", site_on=True)
    return staff


def test_book_a_visit_from_the_gyms_page(owner, client):
    page = client.get(reverse("memberapp:site", args=["alpha"])).content.decode()
    assert "Book a visit" in page
    day = timezone.localdate() + timedelta(days=2)
    response = client.post(
        reverse("memberapp:book_visit", args=["alpha"]),
        {"full_name": "Divine Uwera", "phone": "0788555111", "visit_on": day.isoformat()},
    )
    assert "asked=1" in response["Location"]
    lead = Lead.objects.for_gym(owner.gym).get()
    assert lead.full_name == "Divine Uwera" and lead.visit_on == day
    assert lead.status == LeadStatus.NEW


def test_asking_twice_updates_the_first_ask(owner):
    services.ask_for_visit(gym=owner.gym, full_name="Divine", phone="0788555111")
    services.ask_for_visit(gym=owner.gym, full_name="Divine Uwera", phone="0788 555 111")
    assert Lead.objects.for_gym(owner.gym).count() == 1


def test_robots_filling_the_hidden_field_leave_nothing(owner, client):
    client.post(
        reverse("memberapp:book_visit", args=["alpha"]),
        {"full_name": "Bot", "phone": "0788555111", "website": "spam.example"},
    )
    assert not Lead.objects.for_gym(owner.gym).exists()


def test_a_day_too_far_ahead_is_refused(owner):
    with pytest.raises(InvalidDetails):
        services.ask_for_visit(
            gym=owner.gym,
            full_name="Divine",
            phone="0788555111",
            visit_on=timezone.localdate() + timedelta(days=60),
        )


def test_basic_gyms_do_not_take_leads(owner, client):
    gym_plans.start(
        gym=owner.gym,
        members=10,
        actor=owner.person,
        today=timezone.localdate() - timedelta(days=40),
    )
    gym_plans.record_payment(
        gym=owner.gym, months=1, method="momo", reference="x", actor=owner.person
    )
    assert gym_plans.standing(owner.gym).plan.code == Plan.BASIC
    page = client.get(reverse("memberapp:site", args=["alpha"])).content.decode()
    assert "Book a visit" not in page
    with pytest.raises(InvalidDetails):
        services.ask_for_visit(gym=owner.gym, full_name="Divine", phone="0788555111")


def test_new_asks_are_first_on_reach_out_today_and_leave_once_reached(owner, add_staff, sign_in):
    lead = services.ask_for_visit(gym=owner.gym, full_name="Divine Uwera", phone="0788555111")
    module_services.enable_module(gym=owner.gym, code=ATTENDANCE_ACCESS)
    reception = add_staff(owner.gym, "0788000005", Role.RECEPTIONIST)
    client = sign_in(reception)
    page = client.get(reverse("frontdesk:desk")).content.decode()
    assert "Divine Uwera" in page and "asked to visit" in page
    client.post(reverse("sales:reach", args=[lead.public_id]), {"to": "tel:+250788555111"})
    assert services.to_reach(owner.gym, timezone.localdate()) == []
    assert Lead.objects.get(pk=lead.pk).status == LeadStatus.CONTACTED


def test_joining_with_the_same_number_marks_the_lead_joined(owner):
    services.ask_for_visit(gym=owner.gym, full_name="Divine Uwera", phone="0788555111")
    member_services.register_member(
        by=owner.assignment, phone="0788555111", details=MemberDetails(full_name="Divine Uwera")
    )
    assert services.mark_joined(owner.gym) == 1
    assert services.funnel(owner.gym, timezone.localdate(), timezone.localdate()).joined == 1


def test_notes_come_with_premium_only(owner):
    lead = services.add_at_desk(by=owner.assignment, full_name="Divine", phone="0788555111")
    services.add_note(by=owner.assignment, lead=lead, text="Coming Saturday")  # no plan: everything
    gym_plans.start(
        gym=owner.gym,
        members=150,
        actor=owner.person,
        today=timezone.localdate() - timedelta(days=40),
    )
    gym_plans.record_payment(
        gym=owner.gym, months=1, method="momo", reference="x", actor=owner.person
    )
    with pytest.raises(InvalidDetails):
        services.add_note(by=owner.assignment, lead=lead, text="Again")


def test_another_gym_cannot_touch_a_lead(owner, make_gym):
    lead = services.add_at_desk(by=owner.assignment, full_name="Divine", phone="0788555111")
    other = make_gym("Bravo Fitness", "0788000002", "Bosco")
    with pytest.raises(InvalidDetails):
        services.reached(by=other.assignment, lead=lead)


def test_the_list_page_shows_the_follow_up_figures(owner, sign_in):
    services.add_at_desk(by=owner.assignment, full_name="Divine Uwera", phone="0788555111")
    page = sign_in(owner).get(reverse("sales:leads")).content.decode()
    assert "Divine Uwera" in page and "Asked this month" in page


def test_the_desk_reminders_still_work_without_sales(make_gym):
    staff = make_gym("Gamma", "0788000003", "Gaby")
    assert services.to_reach(staff.gym, timezone.localdate()) == []
    assert desk.reminders(staff.gym, timezone.localdate()) == []
