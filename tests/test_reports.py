"""
Tests for the report the receptionist and the owner read.

The point of this page is that every gym has it, with or without company
contracts, and that what you download is what you were looking at.
"""

import io
import uuid
from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook

from apps.attendance import services as attendance
from apps.attendance.models import CheckIn
from apps.billing import services as billing
from apps.billing.services import PaymentInput
from apps.dashboard import services
from apps.gyms.models import Role
from apps.members import services as members
from apps.members.models import Membership
from apps.members.services import MemberDetails
from apps.modules import services as modules
from apps.modules.catalog import ATTENDANCE_ACCESS, PAYMENTS_FINANCE

pytestmark = pytest.mark.django_db


def today():
    return timezone.localdate()


def days(n):
    return today() + timedelta(days=n)


@pytest.fixture
def gym(make_gym):
    """A plain gym: money and check-ins switched on, no company contracts."""
    staff = make_gym("Imbaraga Fitness", "0788000001", "Joselyne Habiyaremye")
    modules.enable_module(gym=staff.gym, code=PAYMENTS_FINANCE)
    modules.enable_module(gym=staff.gym, code=ATTENDANCE_ACCESS)
    return staff


@pytest.fixture
def package(gym):
    return members.create_package(
        by=gym.assignment, name="Monthly", price_rwf=30000, duration_count=1, duration_unit="month"
    )


def member(staff, name, phone):
    return members.register_member(
        by=staff.assignment, phone=phone, details=MemberDetails(full_name=name)
    )


def sell(staff, who, package, payment=None):
    return billing.sell_membership(
        by=staff.assignment,
        member=who,
        package=package,
        start_date=today(),
        idempotency_key=uuid.uuid4(),
        payment=payment,
    )


def came_in(staff, who, day=None):
    visit, _new = attendance.check_in(by=staff.assignment, member=who)
    if day is not None:
        CheckIn.objects.filter(pk=visit.pk).update(
            checked_in_on=day,
            checked_in_at=timezone.make_aware(
                timezone.datetime.combine(day, timezone.datetime.min.time())
            )
            + timedelta(hours=9),
        )
    return visit


def report(gym, **kwargs):
    kwargs.setdefault("start", today().replace(day=1))
    kwargs.setdefault("end", today())
    return services.gym_report(gym.gym, **kwargs)


# --- The figures ------------------------------------------------------------


def test_the_report_counts_money_in_and_subscriptions_sold(gym, package):
    eric = member(gym, "Eric Mugisha", "0788111001")
    grace = member(gym, "Grace Kamanzi", "0788111002")
    sell(gym, eric, package, PaymentInput(method="cash"))
    sell(gym, grace, package, PaymentInput(method="mtn_momo", amount_rwf=10000))

    figures = report(gym)

    assert figures.collected_rwf == 40000  # 30,000 cash and 10,000 part payment
    assert figures.sales_count == 2
    assert figures.sales_value == 60000  # sold is sold, paid for or not
    assert {row["label"] for row in figures.by_method} == {"Cash", "MTN Mobile Money"}
    assert figures.by_package == [{"label": "Monthly", "amount": 60000, "count": 2}]


def test_a_cancelled_sale_is_not_counted_as_sold(gym, package):
    who = member(gym, "Changed Mind", "0788111003")
    sale = sell(gym, who, package, PaymentInput(method="cash"))
    billing.cancel_sale(by=gym.assignment, membership=sale.membership, reason="Wrong package")

    figures = report(gym)

    assert figures.sales_count == 0
    assert figures.sales_value == 0
    assert list(figures.sales) == []


def test_days_outside_the_chosen_stretch_are_left_out(gym, package):
    """
    An invoice cannot be moved to another day (money records are permanent),
    so this moves the stretch of days instead: a sale made today is in a
    report that covers today and out of one that stops before it.
    """
    who = member(gym, "Bought Today", "0788111004")
    sell(gym, who, package)

    inside = services.gym_report(gym.gym, start=days(-7), end=today())
    before = services.gym_report(gym.gym, start=days(-30), end=days(-1))

    assert inside.sales_count == 1
    assert inside.sales.first().invoice.member.full_name == "Bought Today"
    assert before.sales_count == 0


# --- The lists --------------------------------------------------------------


def test_check_ins_are_listed_newest_first(gym, package):
    first = member(gym, "Came Monday", "0788111006")
    second = member(gym, "Came Today", "0788111007")
    for who in (first, second):
        sell(gym, who, package)
    came_in(gym, first, days(-3))
    came_in(gym, second)

    # An explicit stretch of days, so that this still holds on the 1st of a
    # month, when "this month so far" would not reach back three days.
    figures = services.gym_report(gym.gym, start=days(-7), end=today())

    assert figures.visits_count == 2
    assert [visit.member.full_name for visit in figures.visits] == ["Came Today", "Came Monday"]


def test_a_name_narrows_both_lists(gym, package):
    eric = member(gym, "Eric Mugisha", "0788111008")
    grace = member(gym, "Grace Kamanzi", "0788111009")
    for who in (eric, grace):
        sell(gym, who, package)
        came_in(gym, who)

    figures = report(gym, name="eric")

    assert figures.sales_count == 1
    assert figures.visits_count == 1
    assert figures.sales.first().invoice.member.full_name == "Eric Mugisha"
    assert figures.visits.first().member.full_name == "Eric Mugisha"


def test_a_gym_without_payments_still_gets_its_check_ins(make_gym):
    staff = make_gym("Visits Only", "0788000002", "Owner")
    modules.enable_module(gym=staff.gym, code=ATTENDANCE_ACCESS)

    figures = services.gym_report(staff.gym, start=days(-7), end=today())

    assert figures.has_money is False
    assert figures.has_visits is True
    assert figures.sales is None


# --- The page ---------------------------------------------------------------


def test_the_receptionist_and_the_owner_both_reach_the_report(gym, package, add_staff, sign_in):
    who = member(gym, "Eric Mugisha", "0788111010")
    sell(gym, who, package, PaymentInput(method="cash"))
    desk = add_staff(gym.gym, "0788000009", Role.RECEPTIONIST, name="Diana Ndahiro")

    for staff in (gym, desk):
        page = sign_in(staff).get(reverse("dashboard:reports")).content.decode()
        assert "Subscriptions sold" in page
        assert "Eric Mugisha" in page
        assert "30,000 RWF" in page


def test_reports_is_in_both_menus_even_without_company_contracts(gym, add_staff, sign_in):
    """
    A gym with no companies still has a month to report on. Before this, the
    link was only shown when Corporate Wellness was switched on.
    """
    desk = add_staff(gym.gym, "0788000010", Role.RECEPTIONIST, name="Diana Ndahiro")

    for staff, home in ((gym, "gyms:home"), (desk, "frontdesk:desk")):
        page = sign_in(staff).get(reverse(home)).content.decode()
        assert reverse("dashboard:reports") in page


def test_a_trainer_cannot_open_the_report(gym, add_staff, sign_in):
    trainer = add_staff(gym.gym, "0788000011", Role.TRAINER, name="Trainer")

    answer = sign_in(trainer).get(reverse("dashboard:reports"))

    assert answer.status_code in (302, 403)


def test_view_all_shows_the_rest_of_the_list(gym, package, sign_in):
    for number in range(12):
        who = member(gym, f"Member {number:02d}", f"07881120{number:02d}")
        sell(gym, who, package)
    client = sign_in(gym)

    short = client.get(reverse("dashboard:reports")).content.decode()
    assert "View all 12" in short
    assert short.count("<tr>") <= 20  # ten sales plus the summary rows

    everything = client.get(reverse("dashboard:reports"), {"show": "sales"}).content.decode()
    for number in range(12):
        assert f"Member {number:02d}" in everything


def test_the_filters_stay_on_when_opening_a_full_list(gym, package, sign_in):
    eric = member(gym, "Eric Mugisha", "0788111030")
    grace = member(gym, "Grace Kamanzi", "0788111031")
    for who in (eric, grace):
        sell(gym, who, package)

    page = (
        sign_in(gym)
        .get(reverse("dashboard:reports"), {"show": "sales", "name": "eric"})
        .content.decode()
    )

    assert "Eric Mugisha" in page
    assert "Grace Kamanzi" not in page


# --- The downloads ----------------------------------------------------------


def test_the_excel_file_holds_what_the_filters_show(gym, package, sign_in):
    eric = member(gym, "Eric Mugisha", "0788111040")
    grace = member(gym, "Grace Kamanzi", "0788111041")
    for who in (eric, grace):
        sell(gym, who, package, PaymentInput(method="cash"))
    client = sign_in(gym)

    everyone = client.get(reverse("dashboard:report_download", args=["xlsx"]))
    assert everyone["Content-Disposition"].startswith("attachment;")
    text = _excel_text(everyone.content)
    assert "Eric Mugisha" in text and "Grace Kamanzi" in text

    just_eric = client.get(reverse("dashboard:report_download", args=["xlsx"]), {"name": "eric"})
    text = _excel_text(just_eric.content)
    assert "Eric Mugisha" in text
    assert "Grace Kamanzi" not in text


def test_the_pdf_file_is_a_pdf(gym, package, sign_in):
    who = member(gym, "Eric Mugisha", "0788111050")
    sell(gym, who, package, PaymentInput(method="cash"))

    answer = sign_in(gym).get(reverse("dashboard:report_download", args=["pdf"]))

    assert answer["Content-Type"] == "application/pdf"
    assert answer.content.startswith(b"%PDF")


def test_an_unknown_file_type_is_refused(gym, sign_in):
    answer = sign_in(gym).get(reverse("dashboard:report_download", args=["docx"]))

    assert answer.status_code == 404


def _excel_text(content: bytes) -> str:
    book = load_workbook(io.BytesIO(content))
    return "\n".join(
        str(cell.value)
        for sheet in book.worksheets
        for row in sheet.iter_rows()
        for cell in row
        if cell.value is not None
    )


def test_the_report_cannot_be_asked_for_ten_years_at_once(gym, sign_in):
    page = sign_in(gym).get(
        reverse("dashboard:reports"), {"start": "2016-01-01", "end": today().isoformat()}
    )

    assert page.status_code == 200
    assert "shortened" in page.content.decode()


def test_one_gym_never_sees_another_gyms_figures(gym, package, make_gym, sign_in):
    other = make_gym("Other Gym", "0788000003", "Other Owner")
    modules.enable_module(gym=other.gym, code=PAYMENTS_FINANCE)
    other_package = members.create_package(
        by=other.assignment,
        name="Monthly",
        price_rwf=50000,
        duration_count=1,
        duration_unit="month",
    )
    sell(other, member(other, "Someone Else", "0788111060"), other_package, PaymentInput("cash"))
    sell(gym, member(gym, "Our Member", "0788111061"), package, PaymentInput("cash"))

    page = sign_in(gym).get(reverse("dashboard:reports")).content.decode()

    assert "Our Member" in page
    assert "Someone Else" not in page
    assert "50,000 RWF" not in page


def test_a_membership_sold_then_cancelled_leaves_the_list(gym, package, sign_in):
    who = member(gym, "Wrong Package", "0788111070")
    sale = sell(gym, who, package, PaymentInput(method="cash"))
    client = sign_in(gym)
    assert "Wrong Package" in client.get(reverse("dashboard:reports")).content.decode()

    billing.cancel_sale(by=gym.assignment, membership=sale.membership, reason="Wrong one")

    page = client.get(reverse("dashboard:reports")).content.decode()
    assert "Wrong Package" not in page
    assert Membership.objects.for_gym(gym.gym).get(pk=sale.membership.pk).cancelled_at is not None
