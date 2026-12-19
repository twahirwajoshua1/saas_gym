"""
Tenant isolation tests (lock 1).

Two gyms exist. Each test signs in as staff of Alpha Fitness and tries to reach
Bravo Fitness. Every attempt must fail. These tests run on every change.
"""

import uuid

import pytest
from django.urls import reverse

from apps.accounts import services as account_services
from apps.gyms import services, tenancy
from apps.gyms.models import Branch, Role, StaffAssignment
from apps.people import services as people_services

pytestmark = pytest.mark.django_db

PASSWORD = "correct-horse-battery-41"


def make_person_with_login(name, phone):
    person = people_services.create_person(full_name=name, phone=phone)
    return account_services.create_user_account(person=person, password=PASSWORD)


@pytest.fixture
def owner_a():
    return make_person_with_login("Aline Uwase", "0788000001")


@pytest.fixture
def owner_b():
    return make_person_with_login("Bosco Kamanzi", "0788000002")


@pytest.fixture
def gym_a(owner_a):
    gym = services.create_gym(name="Alpha Fitness", owner=owner_a.person)
    services.add_branch(gym=gym, name="A Downtown")
    return gym


@pytest.fixture
def gym_b(owner_b):
    gym = services.create_gym(name="Bravo Fitness", owner=owner_b.person)
    services.add_branch(gym=gym, name="B Secret Branch")
    return gym


def sign_in(client, user):
    client.force_login(user)
    return client.get(reverse("gyms:enter"))


def test_staff_of_one_gym_go_straight_into_it(client, owner_a, gym_a, gym_b):
    response = sign_in(client, owner_a)
    assert response.url == reverse("gyms:home")

    page = client.get(reverse("gyms:home")).content.decode()
    assert "Alpha Fitness" in page
    assert "Bravo Fitness" not in page


def test_branch_list_shows_only_my_gyms_branches(client, owner_a, gym_a, gym_b):
    sign_in(client, owner_a)

    page = client.get(reverse("gyms:branch_list")).content.decode()

    assert "A Downtown" in page
    assert "B Secret Branch" not in page


def test_another_gyms_branch_address_is_not_found(client, owner_a, gym_a, gym_b):
    sign_in(client, owner_a)
    their_branch = Branch.objects.for_gym(gym_b).get(name="B Secret Branch")

    response = client.get(reverse("gyms:branch_detail", args=[their_branch.public_id]))

    assert response.status_code == 404


def test_i_cannot_choose_a_gym_i_do_not_work_at(client, owner_a, gym_a, gym_b):
    sign_in(client, owner_a)

    response = client.post(reverse("gyms:choose"), {"gym": str(gym_b.public_id)})

    assert response.status_code == 403
    assert "Alpha Fitness" in client.get(reverse("gyms:home")).content.decode()


@pytest.mark.parametrize("value", ["not-an-id", "", str(uuid.uuid4())])
def test_choosing_a_nonsense_gym_is_refused(client, owner_a, gym_a, value):
    sign_in(client, owner_a)

    assert client.post(reverse("gyms:choose"), {"gym": value}).status_code == 403


def test_a_tampered_session_does_not_open_another_gym(client, owner_a, gym_a, gym_b):
    sign_in(client, owner_a)
    session = client.session
    session[tenancy.SESSION_KEY] = str(gym_b.public_id)
    session.save()

    response = client.get(reverse("gyms:branch_list"))

    assert response.status_code == 302  # sent away, shown nothing
    assert response.url == reverse("gyms:enter")


def test_removed_staff_lose_access_immediately(client, owner_a, gym_a):
    receptionist = make_person_with_login("Claudine Mukamana", "0788000003")
    assignment = services.assign_staff(
        gym=gym_a, person=receptionist.person, role=Role.RECEPTIONIST
    )
    sign_in(client, receptionist)
    assert client.get(reverse("gyms:home"), follow=True).status_code == 200

    services.remove_staff(assignment=assignment)

    assert client.get(reverse("gyms:home")).status_code == 302


def test_a_closed_gym_cannot_be_opened(client, owner_a, gym_a):
    sign_in(client, owner_a)
    gym_a.is_active = False
    gym_a.save()

    assert client.get(reverse("gyms:home")).status_code == 302


def test_a_receptionist_cannot_open_owner_screens(client, gym_a):
    receptionist = make_person_with_login("Claudine Mukamana", "0788000003")
    services.assign_staff(gym=gym_a, person=receptionist.person, role=Role.RECEPTIONIST)
    sign_in(client, receptionist)

    assert client.get(reverse("gyms:home"), follow=True).status_code == 200
    assert client.get(reverse("gyms:branch_list")).status_code == 403


def test_someone_at_two_gyms_chooses_and_sees_only_the_chosen_one(client, owner_a, gym_a, gym_b):
    services.assign_staff(gym=gym_b, person=owner_a.person, role=Role.BRANCH_MANAGER)

    response = sign_in(client, owner_a)
    assert response.status_code == 200  # the "choose a gym" page
    assert client.get(reverse("gyms:home")).status_code == 302  # nothing chosen yet

    client.post(reverse("gyms:choose"), {"gym": str(gym_b.public_id)})
    page = client.get(reverse("gyms:branch_list")).content.decode()
    assert "B Secret Branch" in page
    assert "A Downtown" not in page


def test_someone_with_no_gym_sees_no_gym_data(client, gym_a):
    outsider = make_person_with_login("Patrick Niyonzima", "0788000009")

    response = sign_in(client, outsider)

    assert response.status_code == 200
    assert "not staff at any gym" in response.content.decode()
    assert client.get(reverse("gyms:branch_list")).status_code == 302


def test_gym_screens_require_sign_in(client, gym_a):
    for name in ["gyms:enter", "gyms:home", "gyms:branch_list"]:
        response = client.get(reverse(name))
        assert response.status_code == 302
        assert response.url.startswith(reverse("accounts:login"))


def test_every_assignment_row_belongs_to_exactly_one_gym(gym_a, gym_b):
    assert StaffAssignment.objects.for_gym(gym_a).count() == 1
    assert StaffAssignment.objects.for_gym(gym_b).count() == 1


# --- Members and packages ---------------------------------------------------
# These use the shared helpers in conftest.py.


@pytest.fixture
def two_gyms_with_data(make_gym):
    from apps.members import services as member_services
    from apps.members.services import MemberDetails

    alpha = make_gym("Alpha Fitness", "0788100001")
    bravo = make_gym("Bravo Fitness", "0788100002")
    details = MemberDetails(full_name="Bravo Secret Member", notes="private note")
    member = member_services.register_member(
        by=bravo.assignment, phone="0788222333", details=details
    )
    package = member_services.create_package(
        by=bravo.assignment,
        name="Bravo VIP",
        price_rwf=90000,
        duration_count=1,
        duration_unit="month",
    )
    return alpha, bravo, member, package


def test_member_and_package_lists_show_nothing_from_another_gym(two_gyms_with_data, sign_in):
    alpha, _bravo, _member, _package = two_gyms_with_data
    client = sign_in(alpha)

    assert "Bravo Secret Member" not in client.get(reverse("frontdesk:people")).content.decode()
    assert "Bravo VIP" not in client.get(reverse("members:package_list")).content.decode()


def test_searching_cannot_find_another_gyms_member(two_gyms_with_data, sign_in):
    alpha, _bravo, _member, _package = two_gyms_with_data
    client = sign_in(alpha)

    for query in ["Bravo", "0788222333", "222333"]:
        page = client.get(reverse("frontdesk:people"), {"q": query}).content.decode()
        assert "Bravo Secret Member" not in page


def test_another_gyms_member_and_package_addresses_are_not_found(two_gyms_with_data, sign_in):
    alpha, _bravo, member, package = two_gyms_with_data
    client = sign_in(alpha)

    assert client.get(reverse("members:member_detail", args=[member.public_id])).status_code == 404
    assert client.get(reverse("members:member_edit", args=[member.public_id])).status_code == 404
    assert client.get(reverse("members:package_edit", args=[package.public_id])).status_code == 404

    changed = client.post(
        reverse("members:member_edit", args=[member.public_id]), {"full_name": "Hacked"}
    )
    archived = client.post(
        reverse("members:package_set_active", args=[package.public_id]), {"active": "no"}
    )
    assert changed.status_code == 404 and archived.status_code == 404
    member.refresh_from_db()
    package.refresh_from_db()
    assert member.full_name == "Bravo Secret Member" and package.is_active


def test_registering_a_number_that_is_a_member_elsewhere_reveals_nothing(
    two_gyms_with_data, sign_in
):
    alpha, _bravo, _member, _package = two_gyms_with_data
    client = sign_in(alpha)

    response = client.post(
        reverse("members:member_register"),
        {"full_name": "Name Typed At Alpha", "phone": "0788222333", "date_of_birth": "1990-05-01"},
        follow=True,
    )

    page = response.content.decode()
    assert "Name Typed At Alpha was registered." in page
    assert "Bravo" not in page and "private note" not in page and "already belongs" not in page
