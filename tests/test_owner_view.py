"""
The owner sees the business, not the desk: the "I also work at the reception
desk" setting, the menu, Today, and numbers written with RWF after them.
"""

import pytest
from django.core.exceptions import PermissionDenied
from django.urls import reverse

from apps.gyms import services as gym_services
from apps.gyms.models import Role
from apps.modules import services as modules
from apps.modules.catalog import ATTENDANCE_ACCESS, PAYMENTS_FINANCE

pytestmark = pytest.mark.django_db


@pytest.fixture
def gym(make_gym):
    staff = make_gym("Alpha Fitness", "0788000001", "Aline Uwase")
    modules.enable_module(gym=staff.gym, code=PAYMENTS_FINANCE)
    modules.enable_module(gym=staff.gym, code=ATTENDANCE_ACCESS)
    return staff


def test_a_gym_without_a_receptionist_has_the_owner_at_the_desk(gym):
    assert gym_services.managers_work_desk(gym.gym) is True


def test_a_receptionist_takes_the_owner_off_the_desk(gym, add_staff):
    add_staff(gym.gym, "0788000010", Role.RECEPTIONIST)
    assert gym_services.managers_work_desk(gym.gym) is False


def test_the_owner_choice_wins_over_the_automatic_answer(gym, add_staff):
    add_staff(gym.gym, "0788000010", Role.RECEPTIONIST)
    gym_services.set_managers_work_desk(by=gym.assignment, works_desk=True)
    gym.gym.refresh_from_db()
    assert gym_services.managers_work_desk(gym.gym) is True
    gym_services.set_managers_work_desk(by=gym.assignment, works_desk=False)
    gym.gym.refresh_from_db()
    assert gym_services.managers_work_desk(gym.gym) is False


def test_only_the_owner_can_change_it(gym, add_staff):
    manager = add_staff(gym.gym, "0788000011", Role.BRANCH_MANAGER)
    with pytest.raises(PermissionDenied):
        gym_services.set_managers_work_desk(by=manager.assignment, works_desk=False)


def test_with_a_receptionist_the_owner_sees_no_desk_and_no_renewals(gym, add_staff, sign_in):
    add_staff(gym.gym, "0788000010", Role.RECEPTIONIST)
    client = sign_in(gym)
    home = client.get(reverse("gyms:home")).content.decode()
    desk_link = f'href="{reverse("frontdesk:desk")}"'
    assert desk_link not in home
    assert reverse("members:member_register") not in home
    assert reverse("dashboard:renewals") not in home.split("</nav>")[0]
    # Opening the desk address by hand leads back to Today.
    response = client.get(reverse("frontdesk:desk"))
    assert response.status_code == 302 and response["Location"] == reverse("gyms:home")


def test_without_a_receptionist_the_owner_still_has_the_desk(gym, sign_in):
    client = sign_in(gym)
    home = client.get(reverse("gyms:home")).content.decode()
    assert f'href="{reverse("frontdesk:desk")}"' in home
    assert client.get(reverse("frontdesk:desk")).status_code == 200


def test_the_owner_changes_the_setting_from_settings(gym, add_staff, sign_in):
    add_staff(gym.gym, "0788000010", Role.RECEPTIONIST)
    client = sign_in(gym)
    page = client.get(reverse("gyms:settings")).content.decode()
    assert "Do you also work at the reception desk?" in page
    client.post(reverse("gyms:desk_setting"), {"works_desk": "yes"})
    gym.gym.refresh_from_db()
    assert gym.gym.managers_work_desk is True
    assert (
        f'href="{reverse("frontdesk:desk")}"' in client.get(reverse("gyms:home")).content.decode()
    )


def test_a_manager_cannot_use_the_setting_address(gym, add_staff, sign_in):
    manager = add_staff(gym.gym, "0788000011", Role.BRANCH_MANAGER)
    response = sign_in(manager).post(reverse("gyms:desk_setting"), {"works_desk": "no"})
    assert response.status_code == 403


def test_the_rwf_follows_the_number():
    from apps.core.templatetags.money import rwf

    assert rwf(492500) == "492,500 RWF"
