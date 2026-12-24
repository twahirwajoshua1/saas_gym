"""The desk's figures agree with its lists, and its rows carry what the pop-ups need."""

import re
import uuid
from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.attendance import services as attendance
from apps.attendance.models import CheckInMethod
from apps.billing import services as billing
from apps.billing.services import PaymentInput
from apps.frontdesk import services
from apps.gyms.models import Role
from tests.test_frontdesk import alpha, branch, monthly, new_member  # noqa: F401

pytestmark = pytest.mark.django_db


def desk_page(gym_staff, add_staff, sign_in):
    desk = add_staff(gym_staff.gym, "0788000005", Role.RECEPTIONIST)
    return sign_in(desk).get(reverse("frontdesk:desk")).content.decode()


def figure(page, label):
    """The number shown on the figure card with this label."""
    pattern = (
        r'<span class="stat-label">' + re.escape(label) + r"</span>"
        r'<span class="stat-value">\s*([^<\s]+)'
    )
    found = re.search(pattern, page)
    assert found, label
    return found.group(1)


def test_need_you_now_counts_everything_in_the_list(alpha, branch, monthly):  # noqa: F811
    eric = new_member(alpha, monthly)
    services.record_self_scan_problem(gym=alpha.gym, branch=branch, kind="expired", member=eric)
    services.record_self_scan_problem(gym=alpha.gym, branch=branch, kind="unknown")

    count = services.needs_you_count(
        problems=services.open_problems(alpha.gym, branch),
        signups=["a sign-up waiting to pay"],
        massage_requests=[],
        member_requests={"payments": [], "phones": ["a phone change"], "messages": []},
    )

    assert count == 4


def test_the_desk_shows_the_same_number_as_its_list(alpha, branch, monthly, add_staff, sign_in):  # noqa: F811
    eric = new_member(alpha, monthly)
    services.record_self_scan_problem(gym=alpha.gym, branch=branch, kind="expired", member=eric)

    page = desk_page(alpha, add_staff, sign_in)

    assert figure(page, "Need you now") == "1"
    assert 'data-alert="no"' in page and "Eric Mugisha" in page


def test_ending_in_7_days_counts_memberships_about_to_end(alpha, monthly, add_staff, sign_in):  # noqa: F811
    new_member(alpha, monthly)  # started today: ends in a month
    grace = new_member(alpha, None, name="Grace Uwase", phone="0788222333")
    billing.sell_membership(
        by=alpha.assignment,
        member=grace,
        package=monthly,
        start_date=timezone.localdate() - timedelta(days=27),  # ends within the week
        idempotency_key=uuid.uuid4(),
        payment=PaymentInput(method="cash"),
    )

    assert services.ending_soon_count(alpha.gym, timezone.localdate()) == 1
    page = desk_page(alpha, add_staff, sign_in)
    assert figure(page, "Ending in 7 days") == "1"
    assert reverse("dashboard:renewals") in page


def test_self_check_ins_are_marked_for_a_green_pop_up_and_desk_ones_are_not(
    alpha,  # noqa: F811
    branch,  # noqa: F811
    monthly,  # noqa: F811
):
    eric = new_member(alpha, monthly)
    grace = new_member(alpha, monthly, name="Grace Uwase", phone="0788222333")
    attendance.check_in(by=alpha.assignment, member=eric, branch=branch, method=CheckInMethod.DOOR)
    attendance.check_in(by=alpha.assignment, member=grace, branch=branch)

    rows = {r.name: r for r in services.arrivals(alpha.gym, timezone.localdate(), branch)}

    assert rows["Eric Mugisha"].by_self and rows["Eric Mugisha"].key.startswith("m")
    assert not rows["Grace Uwase"].by_self


def test_a_name_cannot_inject_html_into_the_pop_up_markers(alpha, branch, add_staff, sign_in):  # noqa: F811
    sneaky = new_member(alpha, None, name="<img src=x onerror=alert(1)>", phone="0788444555")
    services.record_self_scan_problem(gym=alpha.gym, branch=branch, kind="expired", member=sneaky)

    page = desk_page(alpha, add_staff, sign_in)

    assert "<img src=x" not in page
    assert "&lt;img src=x" in page
