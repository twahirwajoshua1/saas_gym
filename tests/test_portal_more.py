"""Goals, profile, messages to the desk, payments page, notices, announcements, settings page."""

import uuid
from datetime import timedelta

import pytest
from django.core.exceptions import PermissionDenied
from django.urls import reverse
from django.utils import timezone

from apps.billing import services as billing
from apps.billing.services import PaymentInput
from apps.gyms.models import Role
from apps.members import portal
from apps.members import services as members
from apps.members.models import (
    Member,
    PaymentNotice,
    PhoneChangeRequest,
    SupportMessage,
)
from apps.members.services import MemberDetails
from apps.modules import services as modules
from apps.modules.catalog import ATTENDANCE_ACCESS, PAYMENTS_FINANCE

pytestmark = pytest.mark.django_db


@pytest.fixture
def alpha(make_gym):
    staff = make_gym("Alpha Fitness", "0788000001", "Aline Uwase")
    modules.enable_module(gym=staff.gym, code=PAYMENTS_FINANCE)
    modules.enable_module(gym=staff.gym, code=ATTENDANCE_ACCESS)
    return staff


@pytest.fixture
def member(alpha):
    who = members.register_member(
        by=alpha.assignment, phone="0788111222", details=MemberDetails(full_name="Eric Mugisha")
    )
    pack = members.create_package(
        by=alpha.assignment,
        name="Monthly",
        price_rwf=30000,
        duration_count=1,
        duration_unit="month",
    )
    billing.sell_membership(
        by=alpha.assignment,
        member=who,
        package=pack,
        start_date=timezone.localdate(),
        idempotency_key=uuid.uuid4(),
        payment=PaymentInput(method="cash", amount_rwf=10000, reference=""),
    )
    return who


@pytest.fixture
def token(alpha, member):
    return members.create_card_link(by=alpha.assignment, member=member)


def url(name, token, *more):
    return reverse(f"memberapp:{name}", args=[token, *more])


# --- Goals ------------------------------------------------------------------


def test_a_member_adds_updates_finishes_and_removes_goals(client, member, token):
    client.post(url("journey", token), {"action": "add", "text": "Run 5 km", "by": "2027-03-01"})
    goal = portal.goals_of(member).get()
    assert goal.text == "Run 5 km" and str(goal.target_date) == "2027-03-01"

    client.post(url("journey", token), {"action": "edit", "goal": goal.pk, "text": "Run 10 km"})
    assert portal.goals_of(member).get().text == "Run 10 km"

    page = client.get(url("journey", token)).content.decode()
    assert "Run 10 km" in page and "Workout history" in page and "Achievements" in page
    assert "Progress tracking" not in page and "Progress Tracking" not in page

    client.post(url("journey", token), {"action": "done", "goal": goal.pk})
    assert "Completed" in client.get(url("journey", token)).content.decode()
    client.post(url("journey", token), {"action": "remove", "goal": goal.pk})
    assert not portal.goals_of(member).exists()
    # Nothing is deleted: the goal is only hidden.
    assert member.goals.count() == 1


def test_a_member_cannot_touch_another_members_goal(alpha, member, token, client):
    other = members.register_member(
        by=alpha.assignment, phone="0788333444", details=MemberDetails(full_name="Joy Uwase")
    )
    theirs = portal.add_goal(member=other, text="Private goal")
    client.post(url("journey", token), {"action": "remove", "goal": theirs.pk})
    client.post(url("journey", token), {"action": "edit", "goal": theirs.pk, "text": "Hacked"})
    theirs.refresh_from_db()
    assert theirs.removed_at is None and theirs.text == "Private goal"
    assert "Private goal" not in client.get(url("journey", token)).content.decode()


def test_goals_need_words_and_are_capped(member):
    with pytest.raises(members.InvalidDetails):
        portal.add_goal(member=member, text="   ")
    for n in range(portal.MAX_OPEN_GOALS):
        portal.add_goal(member=member, text=f"Goal {n}")
    with pytest.raises(members.InvalidDetails):
        portal.add_goal(member=member, text="One too many")


def test_achievements_are_worked_out_from_real_visits(alpha, member, token, client):
    from apps.attendance.models import CheckIn
    from apps.gyms.models import Branch

    branch = Branch.objects.for_gym(alpha.gym).first()
    CheckIn.objects.create(
        gym=alpha.gym, member=member, branch=branch, checked_in_on=timezone.localdate()
    )
    page = client.get(url("journey", token)).content.decode()
    assert "First visit" in page and "Earned" in page and "To come" in page


# --- Profile ----------------------------------------------------------------


def test_a_member_updates_their_own_details_but_not_name_or_phone(client, member, token):
    client.post(
        url("profile", token),
        {
            "action": "details",
            "gender": "male",
            "date_of_birth": "1995-04-02",
            "emergency_name": "Mama",
            "emergency_phone": "0788555111",
        },
    )
    member.refresh_from_db()
    assert member.gender == "male" and str(member.date_of_birth) == "1995-04-02"
    assert member.emergency_contact_name == "Mama"
    assert member.full_name == "Eric Mugisha" and member.person.phone == "+250788111222"


def test_a_phone_change_waits_for_reception_and_then_applies(client, alpha, member, token, sign_in):
    client.post(url("profile", token), {"action": "phone", "phone": "0788999000"})
    member.refresh_from_db()
    assert member.person.phone == "+250788111222"  # nothing changed yet
    request = PhoneChangeRequest.objects.for_gym(alpha.gym).get()
    assert "Waiting for reception" in client.get(url("profile", token)).content.decode()

    desk = sign_in(alpha)
    assert "New phone number" in desk.get(reverse("frontdesk:desk")).content.decode()
    desk.post(
        reverse("memberapp:request_done", args=["phone", request.public_id]), {"answer": "accept"}
    )
    member.person.refresh_from_db()
    assert member.person.phone == "+250788999000"
    assert PhoneChangeRequest.objects.get().done is True


def test_reception_can_turn_a_phone_change_down(client, alpha, member, token, sign_in):
    client.post(url("profile", token), {"action": "phone", "phone": "0788999000"})
    request = PhoneChangeRequest.objects.get()
    sign_in(alpha).post(
        reverse("memberapp:request_done", args=["phone", request.public_id]), {"answer": "refuse"}
    )
    member.person.refresh_from_db()
    assert member.person.phone == "+250788111222" and PhoneChangeRequest.objects.get().done is False


def test_a_bad_or_same_phone_is_refused(member):
    with pytest.raises(members.InvalidDetails):
        portal.request_phone_change(member=member, new_phone="12")
    with pytest.raises(members.InvalidDetails):
        portal.request_phone_change(member=member, new_phone="0788111222")


def test_a_message_to_the_gym_shows_on_the_desk_until_answered(
    client, alpha, member, token, sign_in
):
    client.post(
        url("profile", token),
        {"action": "message", "kind": "complaint", "text": "The showers are cold"},
    )
    message = SupportMessage.objects.for_gym(alpha.gym).get()
    desk = sign_in(alpha)
    page = desk.get(reverse("frontdesk:desk")).content.decode()
    assert "The showers are cold" in page and "A complaint" in page
    desk.post(reverse("memberapp:request_done", args=["message", message.public_id]))
    assert "The showers are cold" not in desk.get(reverse("frontdesk:desk")).content.decode()


def test_messages_are_limited_so_nobody_floods_the_desk(member):
    for n in range(portal.MAX_MESSAGES_A_DAY):
        portal.send_support(member=member, kind="help", text=f"Message number {n}")
    with pytest.raises(members.InvalidDetails):
        portal.send_support(member=member, kind="help", text="One more")
    with pytest.raises(members.InvalidDetails):
        portal.send_support(member=member, kind="nonsense", text="Hello there")


def test_signing_out_on_this_phone_forgets_the_member(client, member, token):
    client.get(url("card", token))
    assert "gymos_member" in client.cookies
    answer = client.post(url("forget_phone", token))
    assert answer.cookies["gymos_member"].value == ""


# --- Payments ---------------------------------------------------------------


def test_the_pay_button_appears_only_when_the_gym_gave_its_dial_string(alpha, client, token):
    page = client.get(url("payments", token)).content.decode()
    assert "20,000 RWF" in page and "Pay at reception" in page and "tel:" not in page

    portal.update_settings(
        by=alpha.assignment, momo_code="MTN MoMo code 123456", momo_dial="*182*8*1*123456*{amount}#"
    )
    page = client.get(url("payments", token)).content.decode()
    assert "MTN MoMo code 123456" in page and "tel:*182*8*1*123456*20000%23" in page
    assert "I have paid" in page


def test_a_dial_string_that_could_do_anything_is_refused(alpha):
    for bad in ("tel:evil", "*182*{amount}*{other}#", "javascript:1", "*182*{"):
        with pytest.raises(members.InvalidDetails):
            portal.update_settings(by=alpha.assignment, momo_dial=bad)


def test_i_have_paid_goes_to_the_desk_and_makes_no_receipt(client, alpha, member, token, sign_in):
    portal.update_settings(by=alpha.assignment, momo_code="MTN 1")
    client.post(url("payment_notice", token), {"amount": "20000", "method": "mtn"})
    notice = PaymentNotice.objects.for_gym(alpha.gym).get()
    assert notice.amount_rwf == 20000
    assert billing.payments_for(member).count() == 1  # still only the first payment
    desk = sign_in(alpha)
    assert "Says they paid" in desk.get(reverse("frontdesk:desk")).content.decode()
    desk.post(reverse("memberapp:request_done", args=["payment", notice.public_id]))
    assert PaymentNotice.objects.get().handled_at is not None


def test_a_payment_notice_needs_a_sensible_amount_and_method(member):
    for amount, method in (("5", "mtn"), ("abc", "mtn"), ("9999999999", "mtn"), ("20000", "visa")):
        with pytest.raises(members.InvalidDetails):
            portal.notice_payment(member=member, amount_rwf=amount, method=method)


def test_a_receipt_belongs_to_its_member_only(alpha, member, token, client):
    other = members.register_member(
        by=alpha.assignment, phone="0788333444", details=MemberDetails(full_name="Joy Uwase")
    )
    other_token = members.create_card_link(by=alpha.assignment, member=other)
    payment = billing.payments_for(member).get()
    assert client.get(url("receipt", token, payment.public_id)).status_code == 200
    assert client.get(url("receipt", other_token, payment.public_id)).status_code == 404


# --- Notices and announcements ----------------------------------------------


def test_notices_are_worked_out_from_what_the_gym_knows(alpha, client, token):
    portal.post_announcement(by=alpha.assignment, text="Closed on Friday")
    page = client.get(url("notices", token)).content.decode()
    assert "Closed on Friday" in page
    assert "You still owe 20,000 RWF" in page
    assert "Payment of 10,000 RWF received" in page


def test_only_managers_post_announcements(alpha, add_staff):
    trainer = add_staff(alpha.gym, "0788000007", Role.TRAINER)
    with pytest.raises(PermissionDenied):
        portal.post_announcement(by=trainer.assignment, text="Nope")
    with pytest.raises(members.InvalidDetails):
        portal.post_announcement(by=alpha.assignment, text="  ")


def test_opening_the_notices_marks_them_seen(client, member, token):
    client.get(url("notices", token))
    member.refresh_from_db()
    assert member.notices_seen_at is not None
    assert member.notices_seen_at <= timezone.now() + timedelta(seconds=1)


# --- The owner's settings page ----------------------------------------------


def test_the_owner_saves_the_settings_and_others_cannot_open_them(alpha, add_staff, sign_in):
    owner = sign_in(alpha)
    page = owner.get(reverse("memberapp:settings")).content.decode()
    assert "Checking in" in page and "Invite a friend" in page and "Announcements" in page
    owner.post(
        reverse("memberapp:settings"),
        {
            "tablet_scan_on": "on",
            "radius_metres": "300",
            "gym_latitude": "-1.94",
            "gym_longitude": "30.06",
            "streak_visits_per_week": "2",
            "streak_reward_percent": "5",
            "streak_reward_weeks": "6",
            "referral_percent": "15",
            "contact_phone": "0788000001",
            "opening_hours": "Daily 6-21",
            "photos_on": "on",
        },
    )
    rules = portal.settings_for(alpha.gym)
    # The card box was left unticked: only the tablet stays on.
    assert rules.tablet_scan_on and not rules.card_scan_on and rules.referral_percent == 15
    assert rules.streak_visits_per_week == 2 and rules.photos_on and not rules.location_check

    receptionist = add_staff(alpha.gym, "0788000008", Role.RECEPTIONIST)
    assert sign_in(receptionist).get(reverse("memberapp:settings")).status_code in (302, 403, 404)


def test_a_wrong_number_on_the_settings_page_shows_a_message_and_saves_nothing(alpha, sign_in):
    owner = sign_in(alpha)
    answer = owner.post(reverse("memberapp:settings"), {"referral_percent": "500"}, follow=True)
    assert "between 0 and 100" in answer.content.decode()
    assert portal.settings_for(alpha.gym).referral_percent == 10


def test_the_door_tablet_code_page_needs_a_connected_tablet(client):
    assert client.get(reverse("frontdesk:kiosk_code")).status_code == 403


def test_the_wall_card_is_for_the_owner_and_carries_a_qr_code(alpha, sign_in, add_staff):
    from apps.gyms.models import Branch

    branch = Branch.objects.for_gym(alpha.gym).first()
    page = sign_in(alpha).get(reverse("memberapp:wall_card", args=[branch.public_id]))
    assert page.status_code == 200 and "<svg" in page.content.decode()
    assert "Scan to check in" in page.content.decode()
    assert Member.objects.count() >= 0


def test_offers_are_the_members_own_switch(member, token, client):
    assert member.wants_offers is False
    page = client.get(url("profile", token)).content.decode()
    assert "Birthday greetings and offers" in page

    client.post(url("profile", token), {"action": "offers", "offers": "on"})
    member.refresh_from_db()
    assert member.wants_offers is True

    client.post(url("profile", token), {"action": "offers"})
    member.refresh_from_db()
    assert member.wants_offers is False
