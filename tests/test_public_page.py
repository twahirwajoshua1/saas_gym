"""
The gym's public page at /g/<short address>/ (decision 0047): readable by
anybody, shows only this gym, and cannot be switched on without an address.
"""

import pytest
from django.core.exceptions import PermissionDenied
from django.urls import reverse

from apps.gyms.models import Role
from apps.members import portal, services
from apps.members.services import InvalidDetails

pytestmark = pytest.mark.django_db


@pytest.fixture
def alpha(make_gym):
    return make_gym("Alpha Fitness", "0788000001", "Aline Uwase")


@pytest.fixture
def manager(alpha, add_staff):
    return add_staff(alpha.gym, "0788000009", Role.BRANCH_MANAGER, "Marc Habimana")


def publish(staff, slug="alpha", **more):
    portal.update_settings(by=staff.assignment, site_slug=slug, site_on=True, **more)


def page(client, slug="alpha"):
    return client.get(reverse("memberapp:site", args=[slug]))


def test_a_page_that_is_switched_on_shows_the_gym(alpha, client):
    services.create_service(by=alpha.assignment, name="Swimming", price_rwf=3000)
    publish(
        alpha,
        about_text="A friendly gym by the lake.",
        street_address="KG 11 Ave, Kigali",
        opening_hours="Mon-Fri 05:30-21:00",
        contact_phone="0788123456",
    )

    answer = page(client)
    html = answer.content.decode()

    assert answer.status_code == 200
    assert "Alpha Fitness" in html and "A friendly gym by the lake." in html
    assert "Mon-Fri 05:30-21:00" in html and "KG 11 Ave, Kigali" in html
    assert "google.com/maps" in html and "wa.me/" in html and "tel:0788123456" in html
    assert "Swimming" in html and "3,000" in html


def test_a_price_on_the_page_leads_into_signing_up(alpha, client):
    pool = services.create_service(by=alpha.assignment, name="Swimming", price_rwf=3000)
    publish(alpha)

    html = page(client).content.decode()

    assert f"pick_service={pool.public_id}" in html


def test_the_sign_up_page_opens_the_price_that_was_tapped(alpha, client):
    pool = services.create_service(by=alpha.assignment, name="Swimming", price_rwf=3000)

    html = client.get(
        reverse("members:join", args=[alpha.gym.public_id]), {"pick_service": str(pool.public_id)}
    ).content.decode()

    assert f'data-picked-service="{pool.public_id}"' in html


def test_the_address_works_in_any_letter_case(alpha, client):
    publish(alpha)

    assert page(client, "ALPHA").status_code == 200


def test_nothing_is_shown_until_it_is_switched_on(alpha, client):
    portal.update_settings(by=alpha.assignment, site_slug="alpha")

    assert page(client).status_code == 404


def test_an_unknown_address_is_not_found(client):
    assert page(client, "nobody").status_code == 404


def test_a_gym_that_is_switched_off_has_no_page(alpha, client):
    publish(alpha)
    alpha.gym.is_active = False
    alpha.gym.save()

    assert page(client).status_code == 404


def test_the_page_never_shows_another_gym_or_any_member(alpha, make_gym, client):
    bravo = make_gym("Bravo Fitness", "0788000002", "Bosco Kamanzi")
    services.create_service(by=bravo.assignment, name="Bravo Sauna", price_rwf=7777)
    services.register_member(
        by=alpha.assignment,
        phone="0788111111",
        details=services.MemberDetails(full_name="Clarisse Mbabazi"),
    )
    publish(alpha)

    html = page(client).content.decode()

    assert "Bravo" not in html and "7,777" not in html
    assert "Clarisse" not in html and "0788111111" not in html


def test_two_gyms_cannot_have_the_same_address(alpha, make_gym):
    bravo = make_gym("Bravo Fitness", "0788000002", "Bosco Kamanzi")
    publish(alpha, "shared")

    with pytest.raises(InvalidDetails) as problem:
        portal.update_settings(by=bravo.assignment, site_slug="shared")

    assert problem.value.reason == "taken"


@pytest.mark.parametrize("slug", ["ab", "Has Space", "-start", "end-", "a--b", "x" * 41, "über"])
def test_a_badly_formed_address_is_refused(alpha, slug):
    with pytest.raises(InvalidDetails) as problem:
        portal.update_settings(by=alpha.assignment, site_slug=slug)

    assert problem.value.reason == "invalid"


@pytest.mark.parametrize("slug", ["admin", "platform", "join", "card"])
def test_system_words_cannot_be_an_address(alpha, slug):
    with pytest.raises(InvalidDetails) as problem:
        portal.update_settings(by=alpha.assignment, site_slug=slug)

    assert problem.value.reason == "reserved"


def test_the_page_cannot_be_switched_on_without_an_address(alpha):
    with pytest.raises(InvalidDetails) as problem:
        portal.update_settings(by=alpha.assignment, site_on=True)

    assert problem.value.field == "site_slug"


def test_only_the_owner_changes_the_page(alpha, manager):
    with pytest.raises(PermissionDenied):
        portal.update_settings(by=manager.assignment, site_slug="mine")


def test_the_owner_sets_the_page_from_the_settings_screen(alpha, sign_in, client):
    owner = sign_in(alpha)

    owner.post(
        reverse("memberapp:settings"),
        {"site_slug": "alpha-gym", "site_on": "on", "about_text": "Hello"},
    )

    assert page(client, "alpha-gym").status_code == 200


def test_clearing_the_address_frees_it(alpha, make_gym):
    bravo = make_gym("Bravo Fitness", "0788000002", "Bosco Kamanzi")
    publish(alpha, "shared")
    portal.update_settings(by=alpha.assignment, site_on=False, site_slug="")

    portal.update_settings(by=bravo.assignment, site_slug="shared")

    assert bravo.gym.site_slug == "shared"


# --- The class timetable on the page ---


def switch_classes_on(staff):
    from apps.modules import services as module_services
    from apps.modules.catalog import ATTENDANCE_ACCESS, PAYMENTS_FINANCE, TRAINING_CLASSES

    for code in (PAYMENTS_FINANCE, ATTENDANCE_ACCESS, TRAINING_CLASSES):
        module_services.enable_module(gym=staff.gym, code=code)


@pytest.fixture
def classes_on(alpha):
    switch_classes_on(alpha)
    return alpha


def timetable_class(staff, name="Aerobics", price=3000, places=5, first_day=None):
    from datetime import time, timedelta

    from django.utils import timezone

    from apps.classes import services as classes
    from apps.gyms.models import Branch

    if price:
        services.create_service(by=staff.assignment, name=name, price_rwf=price)
    kind = classes.save_class_type(by=staff.assignment, name=name, places=places)
    made = classes.add_to_timetable(
        by=staff.assignment,
        class_type=kind,
        branch=Branch.objects.for_gym(staff.gym).first(),
        first_day=first_day or timezone.localdate() + timedelta(days=1),
        at=time(18, 0),
    )
    return made[0]


def test_the_page_lists_the_coming_classes_with_places_left(classes_on, client):
    timetable_class(classes_on)
    publish(classes_on)

    html = page(client).content.decode()

    assert "Classes this week" in html and "Aerobics" in html and "18:00" in html
    assert "5 places left" in html and "3,000" in html
    assert "/class/" in html  # a priced class leads into signing up


def test_a_class_without_a_price_is_listed_but_cannot_be_signed_up_for(classes_on, client):
    timetable_class(classes_on, name="Yoga", price=0)
    publish(classes_on)

    html = page(client).content.decode()

    assert "Yoga" in html and "/class/" not in html


def test_called_off_and_far_away_classes_are_left_out(classes_on, client):
    from datetime import timedelta

    from django.utils import timezone

    from apps.classes import services as classes

    called_off = timetable_class(classes_on, name="Boxing")
    classes.cancel_session(by=classes_on.assignment, session=called_off, reason="Coach ill")
    timetable_class(
        classes_on, name="Spinning", first_day=timezone.localdate() + timedelta(days=20)
    )
    publish(classes_on)

    html = page(client).content.decode()

    # (The prices list still names the services; only the timetable section is checked.)
    assert "Classes this week" not in html and "18:00" not in html


def test_the_timetable_names_no_coach_and_no_other_gym(alpha, make_gym, add_staff, client):
    other = make_gym("Beta Fitness", "0788000002", "Ben Kamali")
    for staff in (alpha, other):
        switch_classes_on(staff)
    timetable_class(alpha, name="Aerobics")
    timetable_class(other, name="Beta Pump")
    publish(alpha)

    html = page(client).content.decode()

    assert "Aerobics" in html and "Beta Pump" not in html
    assert "Aline Uwase" not in html


def test_no_timetable_while_the_classes_module_is_off(alpha, client):
    from apps.modules import services as module_services
    from apps.modules.catalog import TRAINING_CLASSES

    switch_classes_on(alpha)
    timetable_class(alpha)
    module_services.disable_module(gym=alpha.gym, code=TRAINING_CLASSES)
    publish(alpha)

    assert "Classes this week" not in page(client).content.decode()
