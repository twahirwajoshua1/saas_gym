"""Companies that are not on Gym OS: the gym keeps them itself. Decision 0069."""

from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.corporate import paper
from apps.corporate import services as corp
from apps.corporate.models import Company, ContractStatus, Employee
from apps.members.models import Service
from apps.members.services import InvalidDetails
from tests.test_corporate_screens import gym  # noqa: F401  (fixture)

pytestmark = pytest.mark.django_db


@pytest.fixture
def rtda(gym):  # noqa: F811
    today = timezone.localdate()
    contract = paper.add_company(
        by=gym.assignment, name="RTDA", start_date=today, end_date=today + timedelta(days=365)
    )
    service = Service.objects.for_gym(gym.gym).get(name="Gym")
    corp.fill_prices(
        by=gym.assignment,
        contract=contract,
        prices=corp.GymPrices(payment_days=30, each_service={service.id: 2500}),
    )
    contract.refresh_from_db()
    return contract.company


def test_the_paper_prices_count_at_once(gym, rtda):  # noqa: F811
    contract = rtda.contracts.get()
    assert contract.status == ContractStatus.APPROVED
    assert corp.running_contract(gym.gym, rtda.id, timezone.localdate()) == contract


def test_the_gym_adds_a_company_from_its_screen(gym, sign_in):  # noqa: F811
    today = timezone.localdate()
    response = sign_in(gym).post(
        reverse("corporate:paper_new"),
        {
            "name": "EDCL",
            "start_date": today.isoformat(),
            "end_date": (today + timedelta(days=90)).isoformat(),
        },
    )
    assert response.status_code == 302 and "/prices/" in response["Location"]
    assert Company.objects.get(name="EDCL").managed_by_gym_id == gym.gym.id


def test_pasting_a_list_adds_people_without_staff_numbers(gym, rtda, sign_in):  # noqa: F811
    client = sign_in(gym)
    client.post(
        reverse("corporate:paper_add", args=[rtda.public_id]),
        {"pasted": "Aline Uwase, 0788 123 456, Finance\nEric Mugisha - 0788654321\nno phone here"},
    )
    names = sorted(e.full_name for e in Employee.objects.filter(company=rtda))
    assert names == ["Aline Uwase", "Eric Mugisha"]
    assert Employee.objects.get(person__full_name="Aline Uwase").department == "Finance"


def test_the_invitation_gives_listed_staff_their_card(gym, rtda, client):  # noqa: F811
    employee = paper.add_employee(
        by=gym.assignment, company=rtda, full_name="Aline", phone="0788123456"
    )
    url = reverse("corporate:join", args=[rtda.invite_token])
    assert "Get my card" in client.get(url).content.decode()
    response = client.post(url, {"phone": "0788 123 456"})
    assert response["Location"] == reverse("corporate:card", args=[employee.card_token])


def test_somebody_not_listed_waits_for_reception(gym, rtda, client, sign_in):  # noqa: F811
    url = reverse("corporate:join", args=[rtda.invite_token])
    assert "Let's add you" in client.post(url, {"phone": "0788999000"}).content.decode()
    page = client.post(url, {"full_name": "Jean Bosco", "phone": "0788999000", "department": "IT"})
    assert "show your RTDA staff card" in page.content.decode()
    waiting = paper.waiting(rtda).get()
    assert not waiting.is_active
    desk = sign_in(gym)
    desk.post(
        reverse("corporate:paper_confirm", args=[rtda.public_id, waiting.public_id]), {"saw": "yes"}
    )
    waiting.refresh_from_db()
    assert waiting.is_active and waiting.asked_at is None


def test_another_gym_cannot_touch_this_companys_list(gym, rtda, make_gym):  # noqa: F811
    other = make_gym("Bravo", "0788000002", "Bosco")
    with pytest.raises(InvalidDetails):
        paper.add_employee(by=other.assignment, company=rtda, full_name="X", phone="0788111999")


def test_companies_with_officers_stay_theirs(gym):  # noqa: F811
    company = corp.create_company(name="Kigali Bank", tin="", actor=None).company
    with pytest.raises(InvalidDetails):
        paper.add_employee(by=gym.assignment, company=company, full_name="X", phone="0788111999")


def test_a_wrong_link_finds_nothing(client):
    assert client.get(reverse("corporate:join", args=["x" * 24])).status_code == 404


def test_reception_moves_a_card_to_a_new_phone(gym, rtda, sign_in):  # noqa: F811
    employee = paper.add_employee(
        by=gym.assignment, company=rtda, full_name="Aline", phone="0788123456"
    )
    Employee.objects.filter(pk=employee.pk).update(device_hash="old-phone")
    sign_in(gym).post(
        reverse("corporate:paper_new_phone", args=[rtda.public_id, employee.public_id])
    )
    employee.refresh_from_db()
    assert employee.device_hash == ""
