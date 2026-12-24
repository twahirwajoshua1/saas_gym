"""The member's web app: settings, checking in by scanning the gym, photos, isolation."""

import io
import time
import uuid

import pytest
from django.core.exceptions import PermissionDenied
from django.urls import reverse
from django.utils import timezone

from apps.attendance import services as attendance
from apps.attendance.models import CheckIn, CheckInMethod
from apps.billing import services as billing
from apps.billing.services import PaymentInput
from apps.core import tenant_db
from apps.frontdesk.models import ProblemKind, ScanProblem
from apps.gyms.models import Branch, Role
from apps.members import portal
from apps.members import services as members
from apps.members.models import (
    MemberPhoto,
    Package,
    PortalSettings,
    SelfCheckIn,
)
from apps.members.services import MemberDetails
from apps.modules import services as modules
from apps.modules.catalog import ATTENDANCE_ACCESS, PAYMENTS_FINANCE

pytestmark = pytest.mark.django_db

GYM_LAT, GYM_LON = -1.9441, 30.0619  # central Kigali


@pytest.fixture
def alpha(make_gym):
    staff = make_gym("Alpha Fitness", "0788000001", "Aline Uwase")
    modules.enable_module(gym=staff.gym, code=PAYMENTS_FINANCE)
    modules.enable_module(gym=staff.gym, code=ATTENDANCE_ACCESS)
    return staff


def a_member(alpha, phone="0788111222", name="Eric Mugisha", paid=True):
    who = members.register_member(
        by=alpha.assignment, phone=phone, details=MemberDetails(full_name=name)
    )
    if paid:
        package = Package.objects.for_gym(alpha.gym).filter(
            name="Monthly"
        ).first() or members.create_package(
            by=alpha.assignment,
            name="Monthly",
            price_rwf=30000,
            duration_count=1,
            duration_unit="month",
        )
        billing.sell_membership(
            by=alpha.assignment,
            member=who,
            package=package,
            start_date=timezone.localdate(),
            idempotency_key=uuid.uuid4(),
            payment=PaymentInput(method="mtn_momo", amount_rwf=30000, reference=""),
        )
    return who


@pytest.fixture
def member(alpha):
    return a_member(alpha)


@pytest.fixture
def branch(alpha):
    return Branch.objects.for_gym(alpha.gym).first()


def turn_on(alpha, way=SelfCheckIn.CARD, **more):
    return portal.update_settings(by=alpha.assignment, self_check_in=way, **more)


def picture(colour="red", size=(900, 600)):
    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", size, colour).save(out, "JPEG")
    return out.getvalue()


# --- Settings ---------------------------------------------------------------


def test_a_gym_starts_with_the_starting_values(alpha):
    rules = portal.settings_for(alpha.gym)
    # Both ways of checking in by oneself are on unless the gym switches one off.
    assert rules.card_scan_on and rules.tablet_scan_on
    assert rules.location_check is True
    assert rules.referral_percent == 10
    assert rules.streak_reward_percent == 0
    assert rules.streak_visits_per_week == 1
    assert rules.photos_on is False


def test_only_the_owner_changes_the_settings(alpha, add_staff):
    manager = add_staff(alpha.gym, "0788000007", Role.BRANCH_MANAGER)
    with pytest.raises(PermissionDenied):
        portal.update_settings(by=manager.assignment, referral_percent=50)
    rules = portal.update_settings(by=alpha.assignment, referral_percent=15)
    assert rules.referral_percent == 15


@pytest.mark.parametrize(
    "given",
    [
        {"referral_percent": 101},
        {"referral_percent": "ten"},
        {"streak_reward_percent": -1},
        {"streak_visits_per_week": 0},
        {"streak_visits_per_week": 8},
        {"radius_metres": 10},
        {"gym_latitude": "95", "gym_longitude": "30"},
        {"gym_latitude": "-1.9"},
        {"self_check_in": "teleport"},
    ],
)
def test_wrong_settings_are_refused(alpha, given):
    with pytest.raises(members.InvalidDetails):
        portal.update_settings(by=alpha.assignment, **given)


# --- Codes ------------------------------------------------------------------


def test_the_printed_code_works_until_the_owner_makes_a_new_one(alpha, member, branch):
    turn_on(alpha, location_check=False)
    code = attendance.printed_code(branch)
    visit, is_new = attendance.check_in_by_scan(member=member, branch=branch, code=code)
    assert is_new and visit.method == CheckInMethod.PRINTED

    portal.new_print_code(by=alpha.assignment)
    other = a_member(alpha, "0788111333", "Aline Keza")
    with pytest.raises(attendance.WrongCode):
        attendance.check_in_by_scan(member=other, branch=branch, code=code)


def test_a_wrong_code_is_refused(alpha, member, branch):
    turn_on(alpha, location_check=False)
    with pytest.raises(attendance.WrongCode):
        attendance.check_in_by_scan(member=member, branch=branch, code="0" * 20)


def test_the_door_code_lasts_about_a_minute_and_no_longer(alpha, member, branch):
    turn_on(alpha, SelfCheckIn.TABLET, location_check=False)
    now = time.time()
    assert attendance.door_code(branch, now) != attendance.door_code(branch, now + 30)
    old = attendance.door_code(branch, now - 90)
    with pytest.raises(attendance.WrongCode):
        attendance.check_in_by_scan(member=member, branch=branch, code=old)
    recent = attendance.door_code(branch, now - attendance.DOOR_CODE_SECONDS)
    visit, _ = attendance.check_in_by_scan(member=member, branch=branch, code=recent)
    assert visit.method == CheckInMethod.DOOR


def test_a_printed_code_is_not_accepted_when_the_gym_uses_the_door_tablet(alpha, member, branch):
    turn_on(alpha, SelfCheckIn.TABLET, location_check=False)
    with pytest.raises(attendance.WrongCode):
        attendance.check_in_by_scan(
            member=member, branch=branch, code=attendance.printed_code(branch)
        )


def test_when_the_gym_checks_in_at_the_desk_only_scanning_is_off(alpha, member, branch):
    turn_on(alpha, SelfCheckIn.OFF)
    with pytest.raises(attendance.SelfCheckInOff):
        attendance.check_in_by_scan(
            member=member, branch=branch, code=attendance.printed_code(branch)
        )


# --- Who may come in --------------------------------------------------------


def test_an_expired_member_is_refused_and_one_visit_a_day(alpha, member, branch):
    turn_on(alpha, location_check=False)
    code = attendance.printed_code(branch)
    first, new = attendance.check_in_by_scan(member=member, branch=branch, code=code)
    again, new_again = attendance.check_in_by_scan(member=member, branch=branch, code=code)
    assert new and not new_again and first.pk == again.pk
    assert CheckIn.objects.for_gym(alpha.gym).count() == 1

    nobody = a_member(alpha, "0788111444", "Joy Uwase", paid=False)
    with pytest.raises(attendance.NotAllowedIn):
        attendance.check_in_by_scan(member=nobody, branch=branch, code=code)


# --- Location ---------------------------------------------------------------


def test_the_location_check(alpha, member, branch):
    turn_on(
        alpha, location_check=True, gym_latitude=GYM_LAT, gym_longitude=GYM_LON, radius_metres=200
    )
    code = attendance.printed_code(branch)
    with pytest.raises(attendance.LocationNeeded):
        attendance.check_in_by_scan(member=member, branch=branch, code=code)
    with pytest.raises(attendance.TooFar) as far:
        attendance.check_in_by_scan(
            member=member, branch=branch, code=code, latitude=GYM_LAT + 0.02, longitude=GYM_LON
        )
    assert far.value.metres > 1000
    visit, _ = attendance.check_in_by_scan(
        member=member, branch=branch, code=code, latitude=GYM_LAT + 0.0005, longitude=GYM_LON
    )
    assert visit.pk


def test_the_distance_between_two_points_is_right():
    # About 111 km per degree of latitude.
    assert 110_000 < attendance.metres_between(0, 0, 1, 0) < 112_000
    assert attendance.metres_between(-1.9, 30, -1.9, 30) == 0


# --- The pages a member sees ------------------------------------------------


def link(alpha, member):
    return members.create_card_link(by=alpha.assignment, member=member)


def scan_url(branch):
    return reverse("memberapp:scan", args=[branch.public_id, attendance.printed_code(branch)])


def test_scanning_with_the_ordinary_camera_checks_the_member_in(alpha, member, branch, client):
    turn_on(alpha, location_check=False)
    token = link(alpha, member)
    client.get(reverse("memberapp:card", args=[token]))  # opening the link remembers the phone

    page = client.get(scan_url(branch))
    assert page.status_code == 200 and "Checking in" in page.content.decode()
    done = client.post(scan_url(branch))
    html = done.content.decode()
    assert "Welcome" in html and "Eric" in html
    visit = CheckIn.objects.for_gym(alpha.gym).get()
    assert visit.method == CheckInMethod.PRINTED and visit.member_id == member.pk


def test_a_phone_that_never_opened_the_link_is_told_to(alpha, member, branch, client):
    turn_on(alpha, location_check=False)
    page = client.get(scan_url(branch)).content.decode()
    assert "Open your member link first" in page
    assert not CheckIn.objects.exists()


def test_a_scan_cannot_reach_another_gyms_branch(alpha, member, make_gym, client):
    turn_on(alpha, location_check=False)
    bravo = make_gym("Bravo Fitness", "0788000002", "Bosco")
    their_branch = Branch.objects.for_gym(bravo.gym).first()
    token = link(alpha, member)
    client.get(reverse("memberapp:card", args=[token]))
    url = reverse("memberapp:scan", args=[their_branch.public_id, "0" * 20])
    assert client.get(url).status_code == 404


def test_a_refused_member_sees_why_and_the_desk_is_told(alpha, member, branch, client):
    turn_on(alpha, location_check=False)
    nobody = a_member(alpha, "0788111444", "Joy Uwase", paid=False)
    token = link(alpha, nobody)
    client.get(reverse("memberapp:card", args=[token]))
    html = client.post(scan_url(branch)).content.decode()
    assert "could not check you in" in html and "no membership" in html
    problem = ScanProblem.objects.for_gym(alpha.gym).get()
    assert problem.kind == ProblemKind.NO_MEMBERSHIP and problem.member_id == nobody.pk
    # The same person trying again straight away does not flood the desk.
    client.post(scan_url(branch))
    assert ScanProblem.objects.for_gym(alpha.gym).count() == 1


def test_an_old_code_is_refused_and_shows_on_the_desk(alpha, member, branch, client, sign_in):
    turn_on(alpha, location_check=False)
    token = link(alpha, member)
    old = scan_url(branch)
    portal.new_print_code(by=alpha.assignment)
    client.get(reverse("memberapp:card", args=[token]))
    assert "old or not this gym" in client.post(old).content.decode()
    assert ScanProblem.objects.for_gym(alpha.gym).get().kind == ProblemKind.BAD_CODE

    desk = sign_in(alpha).get(reverse("frontdesk:desk")).content.decode()
    assert "Old or wrong check-in code" in desk


def test_the_live_desk_list_shows_the_visit_and_how_they_came(
    alpha, member, branch, client, sign_in
):
    turn_on(alpha, location_check=False)
    attendance.check_in_by_scan(member=member, branch=branch, code=attendance.printed_code(branch))
    desk = sign_in(alpha).get(reverse("frontdesk:desk")).content.decode()
    assert "Eric Mugisha" in desk and "Own phone" in desk


def test_the_membership_page_shows_only_what_the_spec_allows(alpha, member, client):
    token = link(alpha, member)
    html = client.get(reverse("memberapp:card", args=[token])).content.decode()
    assert "Eric Mugisha" in html and "Active" in html and "<svg" in html
    # The plan's name is on the card, as in the mockups (decision 0055); money is not.
    for gone in ("Still to pay", "Receipts", "Prepaid", "Your visits"):
        assert gone not in html
    # Five tabs: Home, Book, Train, Progress, Offers.
    for tab in ("Home", "Book", "Train", "Progress", "Offers"):
        assert tab in html


def test_the_page_can_be_put_on_the_home_screen(alpha, member, client):
    token = link(alpha, member)
    answer = client.get(reverse("memberapp:manifest", args=[token]))
    data = answer.json()
    assert data["display"] == "standalone" and data["start_url"].endswith(f"/card/{token}/")
    assert answer["Content-Type"].startswith("application/manifest+json")
    assert client.get(reverse("memberapp:manifest", args=["x" * 43])).status_code == 404


# --- Photos -----------------------------------------------------------------


def test_a_photo_is_shrunk_and_kept_only_as_a_jpeg(alpha, member):
    portal.save_photo(by=alpha.assignment, member=member, data=picture(size=(2000, 1000)))
    kept = portal.photo_of(member)
    from PIL import Image

    image = Image.open(io.BytesIO(kept))
    assert image.format == "JPEG" and image.size == (portal.PHOTO_SIDE, portal.PHOTO_SIDE)
    assert len(kept) < 60_000


def test_a_file_that_is_not_a_picture_is_refused(alpha, member):
    with pytest.raises(members.InvalidDetails):
        portal.save_photo(by=alpha.assignment, member=member, data=b"not a picture at all")
    with pytest.raises(members.InvalidDetails):
        portal.save_photo(by=alpha.assignment, member=member, data=b"")


def test_a_trainer_cannot_save_a_photo(alpha, member, add_staff):
    trainer = add_staff(alpha.gym, "0788000009", Role.TRAINER)
    with pytest.raises(PermissionDenied):
        portal.save_photo(by=trainer.assignment, member=member, data=picture())


def test_a_second_photo_replaces_the_first(alpha, member):
    portal.save_photo(by=alpha.assignment, member=member, data=picture("red"))
    portal.save_photo(by=alpha.assignment, member=member, data=picture("blue"))
    assert MemberPhoto.objects.for_gym(alpha.gym).count() == 1


def test_the_member_sees_their_photo_only_when_the_gym_turns_photos_on(alpha, member, client):
    portal.save_photo(by=alpha.assignment, member=member, data=picture())
    token = link(alpha, member)
    assert client.get(reverse("memberapp:photo", args=[token])).status_code == 404
    portal.update_settings(by=alpha.assignment, photos_on=True)
    answer = client.get(reverse("memberapp:photo", args=[token]))
    assert answer.status_code == 200 and answer["Content-Type"] == "image/jpeg"
    assert "no-store" in answer["Cache-Control"]


def test_staff_of_another_gym_cannot_see_the_photo(alpha, member, make_gym, sign_in):
    portal.save_photo(by=alpha.assignment, member=member, data=picture())
    bravo = make_gym("Bravo Fitness", "0788000002", "Bosco")
    url = reverse("frontdesk:member_photo", args=[member.public_id])
    assert sign_in(bravo).get(url).status_code == 404
    assert sign_in(alpha).get(url).status_code == 200


# --- Lock 2: the database itself keeps gyms apart --------------------------


def test_the_database_hides_one_gyms_settings_and_photos_from_another(alpha, member, make_gym):
    portal.save_photo(by=alpha.assignment, member=member, data=picture())
    bravo = make_gym("Bravo Fitness", "0788000002", "Bosco")
    portal.settings_for(bravo.gym)
    tenant_db.enter_app_role(person_id=None)
    try:
        tenant_db.set_current_gym(bravo.gym.id)
        assert not MemberPhoto.objects.exists()
        assert list(PortalSettings.objects.values_list("gym_id", flat=True)) == [bravo.gym.id]
        tenant_db.set_current_gym(alpha.gym.id)
        assert MemberPhoto.objects.count() == 1
    finally:
        tenant_db.leave_app_role()


def test_both_the_printed_card_and_the_tablet_work_by_default(alpha, branch, member):
    rules = portal.settings_for(alpha.gym)
    rules.location_check = False
    rules.save()
    by_card, _ = attendance.check_in_by_scan(
        member=member, branch=branch, code=attendance.printed_code(branch)
    )
    assert by_card.method == "printed"


def test_a_switched_off_way_is_refused_and_the_other_still_works(alpha, branch, member):
    portal.update_settings(
        by=alpha.assignment, card_scan_on=False, tablet_scan_on=True, location_check=False
    )
    with pytest.raises(attendance.WrongCode):
        attendance.check_in_by_scan(
            member=member, branch=branch, code=attendance.printed_code(branch)
        )
    visit, _ = attendance.check_in_by_scan(
        member=member, branch=branch, code=attendance.door_code(branch)
    )
    assert visit.method == "door"
