"""Tests for the packages a gym sells."""

import pytest
from django.core.exceptions import PermissionDenied
from django.urls import reverse

from apps.audit.models import AuditEntry
from apps.gyms.models import Role
from apps.members import services
from apps.members.models import Package, Service

pytestmark = pytest.mark.django_db

MONTHLY = {"name": "Monthly", "price_rwf": 30000, "duration_count": 1, "duration_unit": "month"}


@pytest.fixture
def alpha(make_gym):
    return make_gym("Alpha Fitness", "0788000001", "Aline Uwase")


@pytest.fixture
def bravo(make_gym):
    return make_gym("Bravo Fitness", "0788000002", "Bosco Kamanzi")


# --- Rules ------------------------------------------------------------------


def test_the_owner_adds_a_package_and_it_is_recorded(alpha):
    package = services.create_package(by=alpha.assignment, **{**MONTHLY, "name": "  Monthly  "})

    assert package.name == "Monthly"
    assert package.price_rwf == 30000
    assert package.duration_label == "1 month"
    entry = AuditEntry.objects.for_gym(alpha.gym).get(action="package.created")
    assert entry.actor == alpha.person
    assert entry.details["price_rwf"] == 30000


def test_duration_labels():
    assert Package(duration_count=3, duration_unit="month").duration_label == "3 months"
    assert Package(duration_count=1, duration_unit="day").duration_label == "1 day"


@pytest.mark.parametrize("role", [Role.BRANCH_MANAGER, Role.RECEPTIONIST])
def test_only_the_owner_may_add_or_change_packages(alpha, add_staff, role):
    staff = add_staff(alpha.gym, "0788000005", role)
    package = services.create_package(by=alpha.assignment, **MONTHLY)

    with pytest.raises(PermissionDenied):
        services.create_package(by=staff.assignment, **{**MONTHLY, "name": "Other"})
    with pytest.raises(PermissionDenied):
        services.update_package(by=staff.assignment, package=package, **MONTHLY)
    with pytest.raises(PermissionDenied):
        services.set_package_active(by=staff.assignment, package=package, active=False)


def test_removed_staff_cannot_act_even_with_an_old_assignment(alpha, add_staff):
    from apps.gyms import services as gym_services

    second_owner = add_staff(alpha.gym, "0788000005", Role.OWNER)
    gym_services.remove_staff(assignment=second_owner.assignment)

    with pytest.raises(PermissionDenied):
        services.create_package(by=second_owner.assignment, **MONTHLY)


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"name": "   "}, "name"),
        ({"price_rwf": 0}, "price_rwf"),
        ({"price_rwf": -5}, "price_rwf"),
        ({"price_rwf": 30000.5}, "price_rwf"),
        ({"price_rwf": 100_000_001}, "price_rwf"),
        ({"duration_count": 0}, "duration_count"),
        ({"duration_unit": "fortnight"}, "duration_unit"),
    ],
)
def test_wrong_values_are_refused(alpha, change, field):
    with pytest.raises(services.InvalidDetails) as problem:
        services.create_package(by=alpha.assignment, **{**MONTHLY, **change})

    assert problem.value.field == field
    assert not Package.objects.exists()


def test_names_are_unique_within_a_gym_but_not_across_gyms(alpha, bravo):
    services.create_package(by=alpha.assignment, **MONTHLY)

    with pytest.raises(services.InvalidDetails) as problem:
        services.create_package(by=alpha.assignment, **{**MONTHLY, "name": "monthly"})
    assert (problem.value.field, problem.value.reason) == ("name", "duplicate")

    services.create_package(by=bravo.assignment, **MONTHLY)  # a different gym: fine


def test_changing_a_package_records_old_and_new_values(alpha):
    package = services.create_package(by=alpha.assignment, **MONTHLY)

    services.update_package(by=alpha.assignment, package=package, **{**MONTHLY, "price_rwf": 35000})

    package.refresh_from_db()
    assert package.price_rwf == 35000
    entry = AuditEntry.objects.for_gym(alpha.gym).get(action="package.updated")
    assert entry.details == {"price_rwf": {"from": 30000, "to": 35000}}


def test_saving_without_changes_records_nothing(alpha):
    package = services.create_package(by=alpha.assignment, **MONTHLY)

    services.update_package(by=alpha.assignment, package=package, **MONTHLY)

    assert not AuditEntry.objects.filter(action="package.updated").exists()


def test_archive_and_restore_keep_the_package_and_are_recorded(alpha):
    package = services.create_package(by=alpha.assignment, **MONTHLY)

    services.set_package_active(by=alpha.assignment, package=package, active=False)
    assert Package.objects.for_gym(alpha.gym).get().is_active is False

    services.set_package_active(by=alpha.assignment, package=package, active=True)
    actions = list(
        AuditEntry.objects.for_gym(alpha.gym)
        .filter(action__startswith="package.")
        .order_by("id")
        .values_list("action", flat=True)
    )
    assert actions == ["package.created", "package.archived", "package.restored"]


def test_an_owner_cannot_change_another_gyms_package(alpha, bravo):
    theirs = services.create_package(by=bravo.assignment, **MONTHLY)

    with pytest.raises(PermissionDenied):
        services.update_package(by=alpha.assignment, package=theirs, **MONTHLY)
    with pytest.raises(PermissionDenied):
        services.set_package_active(by=alpha.assignment, package=theirs, active=False)


# --- Screens ----------------------------------------------------------------


def test_owner_adds_a_package_through_the_form_typing_the_price_with_a_comma(alpha, sign_in):
    client = sign_in(alpha)

    response = client.post(
        reverse("members:package_create"),
        {"name": "Monthly", "price_rwf": "30,000", "duration_count": "1", "duration_unit": "month"},
        follow=True,
    )

    page = response.content.decode()
    assert "Monthly was added." in page
    assert "30,000 RWF" in page
    assert "1 month, as often as you like" in page
    assert Package.objects.for_gym(alpha.gym).get().price_rwf == 30000


@pytest.mark.parametrize("typed", ["abc", "30.5", "-100", ""])
def test_a_price_that_is_not_a_whole_number_is_explained(alpha, sign_in, typed):
    client = sign_in(alpha)

    response = client.post(
        reverse("members:package_create"),
        {"name": "Monthly", "price_rwf": typed, "duration_count": "1", "duration_unit": "month"},
    )

    assert response.status_code == 200
    assert 'role="alert"' in response.content.decode()
    assert not Package.objects.exists()


def test_a_duplicate_name_is_explained_on_the_form(alpha, sign_in):
    services.create_package(by=alpha.assignment, **MONTHLY)
    client = sign_in(alpha)

    response = client.post(
        reverse("members:package_create"),
        {"name": "monthly", "price_rwf": "25000", "duration_count": "1", "duration_unit": "month"},
    )

    assert "Another package already has this name." in response.content.decode()


def test_edit_and_archive_through_the_screens(alpha, sign_in):
    package = services.create_package(by=alpha.assignment, **MONTHLY)
    client = sign_in(alpha)

    edit_page = client.get(reverse("members:package_edit", args=[package.public_id]))
    assert 'value="30000"' in edit_page.content.decode()

    client.post(
        reverse("members:package_edit", args=[package.public_id]),
        {"name": "Monthly", "price_rwf": "35000", "duration_count": "1", "duration_unit": "month"},
    )
    response = client.post(
        reverse("members:package_set_active", args=[package.public_id]),
        {"active": "no"},
        follow=True,
    )

    page = response.content.decode()
    assert "Monthly was archived." in page
    assert "No longer sold" in page and "Restore" in page
    package.refresh_from_db()
    assert (package.price_rwf, package.is_active) == (35000, False)


def test_a_receptionist_sees_packages_but_has_no_way_to_change_them(alpha, add_staff, sign_in):
    package = services.create_package(by=alpha.assignment, **MONTHLY)
    client = sign_in(add_staff(alpha.gym, "0788000005", Role.RECEPTIONIST))

    page = client.get(reverse("members:package_list")).content.decode()
    assert "Monthly" in page
    assert "Add package" not in page and "Archive" not in page

    assert client.get(reverse("members:package_create")).status_code == 403
    assert client.get(reverse("members:package_edit", args=[package.public_id])).status_code == 403
    toggle = client.post(reverse("members:package_set_active", args=[package.public_id]))
    assert toggle.status_code == 403


def test_a_trainer_cannot_open_packages_or_members(alpha, add_staff, sign_in):
    client = sign_in(add_staff(alpha.gym, "0788000005", Role.TRAINER))

    assert client.get(reverse("members:package_list")).status_code == 403
    assert client.get(reverse("frontdesk:people")).status_code == 403
    page = client.get(reverse("gyms:home")).content.decode()
    assert reverse("frontdesk:people") not in page


def test_archiving_needs_a_post(alpha, sign_in):
    package = services.create_package(by=alpha.assignment, **MONTHLY)
    client = sign_in(alpha)

    url = reverse("members:package_set_active", args=[package.public_id])
    assert client.get(url).status_code == 405


# --- The price grid -----------------------------------------------------------


@pytest.fixture
def swimming(alpha):
    return services.create_service(by=alpha.assignment, name="Swimming", price_rwf=6000)


@pytest.fixture
def sauna(alpha):
    return services.create_service(by=alpha.assignment, name="Sauna", price_rwf=7000)


def test_a_price_typed_into_a_box_becomes_something_the_gym_sells(alpha, swimming):
    services.save_price_grid(by=alpha.assignment, prices={(swimming.pk, "month"): 42000})

    package = Package.objects.for_gym(alpha.gym).get()
    assert package.price_rwf == 42000
    assert package.duration_count == 1
    assert package.duration_unit == "month"
    assert list(package.included_services.all()) == [swimming]


def test_the_grid_names_the_package_so_the_owner_does_not_have_to(alpha, swimming):
    services.save_price_grid(by=alpha.assignment, prices={(swimming.pk, "quarter"): 110000})

    assert Package.objects.for_gym(alpha.gym).get().name == "Swimming, quarterly"


def test_every_length_can_be_priced_at_once(alpha, swimming):
    changed = services.save_price_grid(
        by=alpha.assignment,
        prices={
            (swimming.pk, "month"): 42000,
            (swimming.pk, "quarter"): 110000,
            (swimming.pk, "year"): 400000,
        },
    )

    assert changed == 3
    assert Package.objects.for_gym(alpha.gym).count() == 3


def test_changing_a_box_changes_the_price_rather_than_adding_a_second_package(alpha, swimming):
    services.save_price_grid(by=alpha.assignment, prices={(swimming.pk, "month"): 42000})

    services.save_price_grid(by=alpha.assignment, prices={(swimming.pk, "month"): 45000})

    package = Package.objects.for_gym(alpha.gym).get()
    assert package.price_rwf == 45000


def test_emptying_a_box_stops_selling_it_without_deleting_anything(alpha, swimming):
    """
    Everybody who already bought it keeps what they bought, so the package is
    archived, never removed.
    """
    services.save_price_grid(by=alpha.assignment, prices={(swimming.pk, "month"): 42000})

    services.save_price_grid(by=alpha.assignment, prices={(swimming.pk, "month"): None})

    package = Package.objects.for_gym(alpha.gym).get()
    assert package.is_active is False


def test_the_grid_shows_back_what_was_saved(alpha, swimming, sauna):
    services.save_price_grid(
        by=alpha.assignment,
        prices={(swimming.pk, "month"): 42000, (sauna.pk, "year"): 300000},
    )

    grid = {
        row.name: {cell.key: cell.price_rwf for cell in row.cells}
        for row in services.price_grid(alpha.gym)
    }

    assert grid["Swimming"]["month"] == 42000
    assert grid["Swimming"]["year"] is None
    assert grid["Sauna"]["year"] == 300000
    # One visit is the facility's own price; there is no separate day pass box.
    assert "day" not in grid["Sauna"]


def test_the_grid_leaves_a_package_covering_several_services_alone(alpha, swimming, sauna):
    """
    A bundle is the builder's, not the grid's. The grid must never archive it
    just because no box points at it.
    """
    bundle = services.create_package(
        by=alpha.assignment,
        name="Swim + sauna, monthly",
        price_rwf=80000,
        services=[swimming, sauna],
        duration_count=1,
        duration_unit="month",
    )

    services.save_price_grid(by=alpha.assignment, prices={(swimming.pk, "month"): None})

    bundle.refresh_from_db()
    assert bundle.is_active is True


def test_the_grid_leaves_ticket_bundles_alone(alpha, swimming):
    tickets = services.add_ticket_bundle(
        by=alpha.assignment, service=swimming, visits=15, price_rwf=72000
    )

    services.save_price_grid(by=alpha.assignment, prices={(swimming.pk, "month"): None})

    tickets.refresh_from_db()
    assert tickets.is_active is True


def test_only_the_owner_sets_prices(alpha, add_staff, swimming):
    desk = add_staff(alpha.gym, "0788000066", Role.RECEPTIONIST)

    with pytest.raises(PermissionDenied):
        services.save_price_grid(by=desk.assignment, prices={(swimming.pk, "month"): 42000})


def test_another_gyms_service_cannot_be_priced_here(alpha, bravo):
    theirs = services.create_service(by=bravo.assignment, name="Swimming", price_rwf=6000)

    services.save_price_grid(by=alpha.assignment, prices={(theirs.pk, "month"): 42000})

    assert not Package.objects.for_gym(alpha.gym).exists()


# --- Ticket bundles -----------------------------------------------------------


def test_two_bundle_sizes_are_two_different_things_to_sell(alpha, swimming):
    """Twenty tickets is usually cheaper per visit, so it has its own price."""
    small = services.add_ticket_bundle(
        by=alpha.assignment, service=swimming, visits=5, price_rwf=28000
    )
    large = services.add_ticket_bundle(
        by=alpha.assignment, service=swimming, visits=20, price_rwf=96000
    )

    assert small.visit_count == 5 and large.visit_count == 20
    assert large.price_rwf / 20 < small.price_rwf / 5


def test_a_bundle_is_named_for_what_it_is(alpha, swimming):
    bundle = services.add_ticket_bundle(
        by=alpha.assignment, service=swimming, visits=15, price_rwf=72000
    )

    assert bundle.name == "15 swimming tickets"
    assert bundle.is_count


def test_the_same_bundle_twice_does_not_clash_on_its_name(alpha, swimming):
    first = services.add_ticket_bundle(
        by=alpha.assignment, service=swimming, visits=15, price_rwf=72000
    )
    second = services.add_ticket_bundle(
        by=alpha.assignment, service=swimming, visits=15, price_rwf=70000
    )

    assert first.name != second.name


def test_only_the_owner_adds_a_bundle(alpha, add_staff, swimming):
    desk = add_staff(alpha.gym, "0788000067", Role.RECEPTIONIST)

    with pytest.raises(PermissionDenied):
        services.add_ticket_bundle(by=desk.assignment, service=swimming, visits=5, price_rwf=28000)


def test_the_grid_is_on_the_page_and_saves_from_it(alpha, sign_in, swimming):
    client = sign_in(alpha)

    page = client.get(reverse("members:package_list")).content.decode()
    assert "Save prices" in page
    assert f"price-{swimming.pk}-month" in page

    client.post(reverse("members:price_grid_save"), {f"price-{swimming.pk}-month": "42,000"})

    assert Package.objects.for_gym(alpha.gym).get().price_rwf == 42000


# --- What the receptionist sees ---------------------------------------------


def test_the_receptionist_can_read_the_prices_but_not_change_them(alpha, add_staff, sign_in):
    services.create_package(by=alpha.assignment, **MONTHLY)
    receptionist = add_staff(alpha.gym, "0788000005", Role.RECEPTIONIST)

    page = sign_in(receptionist).get(reverse("members:package_list"))
    body = page.content.decode()

    assert page.status_code == 200
    assert "30,000" in body  # she can read the price list
    assert "Save prices" not in body  # but not the owner's editing controls
    assert "Add package" not in body


def test_the_price_list_and_the_money_page_are_in_the_receptionists_menu(alpha, add_staff, sign_in):
    receptionist = add_staff(alpha.gym, "0788000005", Role.RECEPTIONIST)

    body = sign_in(receptionist).get(reverse("frontdesk:people")).content.decode()

    assert reverse("members:package_list") in body


# --- Numbers only, and only what the gym has ---------------------------------------


def test_money_boxes_take_whole_numbers_only():
    from apps.core.amounts import parse_rwf

    assert parse_rwf("30,000") == 30000 and parse_rwf("30 000") == 30000
    assert parse_rwf("٣٠٠٠٠") == 30000  # Arabic-Indic digits
    for wrong in ("32ded", "ddd", "5.000", "²", "-5", "", "12abc"):
        assert parse_rwf(wrong) is None


def test_a_price_with_letters_saves_nothing_and_names_the_box(alpha, sign_in):
    from apps.members import services as member_services

    sauna = member_services.create_service(by=alpha.assignment, name="Sauna", price_rwf=5000)
    grid = member_services.price_grid(alpha.gym)
    row = next(r for r in grid if r.service == sauna)
    body = {f"door-{sauna.public_id}": "5000"}
    body.update({cell.field_name: "" for cell in row.cells})
    body[row.cells[0].field_name] = "32ded"
    body[row.cells[1].field_name] = "20000"
    client = sign_in(alpha)
    page = client.post(reverse("members:price_grid_save"), body, follow=True).content.decode()
    assert "Nothing was saved" in page and "Sauna" in page
    row = next(r for r in member_services.price_grid(alpha.gym) if r.service == sauna)
    assert all(cell.package is None for cell in row.cells)


def test_tickets_with_words_are_refused(alpha, sign_in):
    from apps.members import services as member_services
    from apps.members.models import Package

    sauna = member_services.create_service(by=alpha.assignment, name="Sauna", price_rwf=5000)
    client = sign_in(alpha)
    url = reverse("members:ticket_bundle_add", args=[sauna.public_id])
    for visits, price in (("ten", "20000"), ("10", "twenty"), ("10", "5.000")):
        page = client.post(url, {"visits": visits, "price_rwf": price}, follow=True)
        assert "were not added" in page.content.decode()
    assert not Package.objects.for_gym(alpha.gym).filter(kind="count").exists()
    client.post(url, {"visits": "10", "price_rwf": "45 000"})
    assert Package.objects.for_gym(alpha.gym).get(kind="count").price_rwf == 45000


def test_unticking_a_facility_hides_it_and_stops_its_own_packages(alpha, sign_in):
    from apps.members import services as member_services
    from apps.members.models import Package

    gym_service = member_services.create_service(by=alpha.assignment, name="Gym", price_rwf=3000)
    pool = member_services.create_service(by=alpha.assignment, name="Swimming", price_rwf=4000)
    tickets = member_services.add_ticket_bundle(
        by=alpha.assignment, service=pool, visits=10, price_rwf=35000
    )
    both = member_services.create_package(
        by=alpha.assignment,
        name="Gym and pool",
        price_rwf=50000,
        services=[gym_service, pool],
        duration_count=1,
        duration_unit="month",
    )
    client = sign_in(alpha)
    client.post(reverse("members:facilities_save"), {"offered": [str(gym_service.public_id)]})
    pool.refresh_from_db()
    assert not pool.is_active
    assert not Package.objects.get(pk=tickets.pk).is_active  # only the pool: stopped
    assert Package.objects.get(pk=both.pk).is_active  # the owner decides about this one
    names = [row.name for row in member_services.price_grid(alpha.gym)]
    assert names == ["Gym"]


def test_only_the_owner_sets_facilities(alpha, add_staff):
    from django.core.exceptions import PermissionDenied

    from apps.gyms.models import Role
    from apps.members import services as member_services

    manager = add_staff(alpha.gym, "0788000011", Role.BRANCH_MANAGER)
    with pytest.raises(PermissionDenied):
        member_services.set_facilities(by=manager.assignment, offered=set())


def test_settings_pages_have_a_way_back(alpha, sign_in):
    page = sign_in(alpha).get(reverse("members:package_list")).content.decode()
    assert f'class="up-link" href="{reverse("gyms:settings")}"' in page


def test_a_new_facility_comes_with_all_its_prices_in_one_step(alpha, sign_in):
    owner = sign_in(alpha)
    owner.post(
        reverse("members:facility_add"),
        {"name": "Karate", "price_rwf": "5,000", "price_month": "40000", "price_year": ""},
    )
    grid = {
        row.name: (row.service.price_rwf, {cell.key: cell.price_rwf for cell in row.cells})
        for row in services.price_grid(alpha.gym)
    }
    assert grid["Karate"] == (5000, {"month": 40000, "quarter": None, "year": None})


def test_a_new_facility_with_a_wrong_price_saves_nothing(alpha, sign_in):
    owner = sign_in(alpha)
    page = owner.post(
        reverse("members:facility_add"),
        {"name": "Karate", "price_rwf": "5000", "price_quarter": "12ab"},
        follow=True,
    ).content.decode()
    assert "Quarterly: write the price in whole francs" in page
    assert not Service.objects.for_gym(alpha.gym).filter(name="Karate").exists()


def test_the_facility_box_has_suggestions_only_once_typed(alpha, sign_in):
    page = sign_in(alpha).get(reverse("members:package_list")).content.decode()
    assert 'data-suggest="facility-names"' in page and "Add another facility" in page
    assert 'list="facility-names"' not in page


# --- "How long is it valid?" -------------------------------------------------


def test_a_package_is_valid_for_the_length_chosen(alpha, swimming, sign_in):
    sign_in(alpha).post(
        reverse("members:package_create"),
        {
            "name": "Swimming, 3 months",
            "price_rwf": "110,000",
            "services": [str(swimming.public_id)],
            "valid_for": "3-month",
        },
    )
    package = Package.objects.for_gym(alpha.gym).get(name="Swimming, 3 months")
    assert (package.kind, package.duration_count, package.duration_unit) == ("time", 3, "month")


def test_a_number_of_visits_is_a_ticketbook(alpha, swimming, sign_in):
    sign_in(alpha).post(
        reverse("members:package_create"),
        {
            "name": "15 swims",
            "price_rwf": "72000",
            "services": [str(swimming.public_id)],
            "valid_for": "visits",
            "visit_count": "15",
            "runs_out": "3-month",
        },
    )
    package = Package.objects.for_gym(alpha.gym).get(name="15 swims")
    assert (package.kind, package.visit_count) == ("count", 15)
    assert (package.duration_count, package.duration_unit) == (3, "month")


def test_the_form_asks_one_question_and_keeps_an_unusual_length(alpha, swimming, sign_in):
    odd = services.create_package(
        by=alpha.assignment,
        name="Two months",
        price_rwf=80000,
        services=[swimming],
        kind="time",
        duration_count=2,
        duration_unit="month",
    )
    page = sign_in(alpha).get(reverse("members:package_edit", args=[odd.public_id]))
    html = page.content.decode()
    assert "How long is it valid?" in html and "Lasts for" not in html
    assert 'value="2-month" selected' in html


def test_a_number_of_visits_needs_how_many(alpha, swimming, sign_in):
    page = (
        sign_in(alpha)
        .post(
            reverse("members:package_create"),
            {
                "name": "Some swims",
                "price_rwf": "72000",
                "services": [str(swimming.public_id)],
                "valid_for": "visits",
            },
        )
        .content.decode()
    )
    assert "How many visits does it give?" in page
    assert not Package.objects.for_gym(alpha.gym).filter(name="Some swims").exists()


def test_the_desk_reads_prices_tickets_and_packages_in_plain_words(
    alpha, swimming, sauna, add_staff, sign_in
):
    services.save_price_grid(by=alpha.assignment, prices={(swimming.pk, "month"): 42000})
    services.create_package(
        by=alpha.assignment,
        name="15 swims",
        price_rwf=72000,
        services=[swimming],
        kind="count",
        visit_count=15,
        duration_count=3,
        duration_unit="month",
    )
    services.create_package(
        by=alpha.assignment,
        name="Swim and sauna",
        price_rwf=60000,
        services=[swimming, sauna],
        kind="time",
        duration_count=1,
        duration_unit="month",
    )
    desk = add_staff(alpha.gym, "0788000044", Role.RECEPTIONIST)
    page = sign_in(desk).get(reverse("members:package_list")).content.decode()
    assert "42,000" in page and "6,000" in page  # monthly and one visit
    assert "15 visits" in page and "use them within 3 months" in page and "72,000 RWF" in page
    assert "Swim and sauna" in page and "One price that covers several facilities" in page
    # Nothing to change and nothing archived on the desk's list.
    assert "No longer sold" not in page and "Save prices" not in page
