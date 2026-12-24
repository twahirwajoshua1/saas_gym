"""
Step 6 (decisions 0052, 0053): platform deals that gyms join, Rwandan foods and
"Ask a nutritionist" by verified nutritionists only, gym-buddy suggestions
between people who both opted in, "trained together" on crews, and company
nutrition talks on employees' cards.
"""

from datetime import timedelta

import pytest
from django.core.exceptions import PermissionDenied
from django.utils import timezone

from apps.accounts.models import User
from apps.attendance.models import CheckIn
from apps.community import nutrition
from apps.community.models import (
    ExpertCredential,
    ExpertStatus,
    FoodItem,
    Profession,
    Profile,
)
from apps.gyms.models import Branch, Role
from apps.members import portal as member_portal
from apps.members.services import InvalidDetails
from tests.community_support import community_gym, into_community, make_crew, member_of, url

pytestmark = pytest.mark.django_db


@pytest.fixture
def platform(make_gym):
    staff = make_gym("Platform Home", "0788000099", owner_name="Platform Admin")
    User.objects.filter(pk=staff.user.pk).update(is_staff=True)
    return User.objects.get(pk=staff.user.pk)


def verified_nutritionist(profile: Profile) -> Profile:
    ExpertCredential.objects.create(
        person=profile.person, profession=Profession.NUTRITIONIST, status=ExpertStatus.APPROVED
    )
    return profile


def joined(client, member, username):
    into_community(client, member, username)
    return Profile.objects.get(username=username)


# --- Platform deals ----------------------------------------------------------------


def test_a_platform_deal_shows_only_at_gyms_that_joined(make_gym, platform, client, add_staff):
    staff = community_gym(make_gym)
    grace = member_of(staff, "0788111111")
    with pytest.raises(PermissionDenied):
        member_portal.create_platform_deal(user=staff.user, partner="Farm", title="x")
    deal = member_portal.create_platform_deal(
        user=platform, partner="Isange Poultry", title="15% off a whole chicken"
    )
    offers = url("home", grace).replace("community/", "offers/")

    assert "Isange Poultry" not in client.get(offers).content.decode()
    desk = add_staff(staff.gym, "0788000555", Role.RECEPTIONIST)
    with pytest.raises(PermissionDenied):
        member_portal.answer_platform_deal(by=desk.assignment, public_id=deal.public_id, join=True)

    member_portal.answer_platform_deal(by=staff.assignment, public_id=deal.public_id, join=True)
    assert "Isange Poultry" in client.get(offers).content.decode()

    member_portal.answer_platform_deal(by=staff.assignment, public_id=deal.public_id, join=False)
    assert "Isange Poultry" not in client.get(offers).content.decode()
    assert member_portal.platform_deal_counts()[deal.id] == (0, 1)


# --- Foods and questions ---------------------------------------------------------------


def test_only_a_verified_nutritionist_adds_foods_and_signs_them(make_gym, client):
    staff = community_gym(make_gym)
    grace = member_of(staff, "0788111111")
    eric = member_of(staff, "0788222222", name="Eric Nkusi")
    me = joined(client, grace, "grace")

    with pytest.raises(PermissionDenied):
        nutrition.add_food(me, name="Isombe", portion="1 cup", kcal=200)

    expert = verified_nutritionist(joined(client, eric, "eric"))
    nutrition.add_food(expert, name="Isombe", portion="1 cup (240 g)", kcal=210)
    page = client.get(url("foods", grace)).content.decode()

    assert "Isombe" in page and "Eric Nkusi" in page and "verified nutritionist" in page
    assert FoodItem.objects.count() == 1


def test_questions_are_answered_in_public_by_a_nutritionist(make_gym, client):
    staff = community_gym(make_gym)
    grace = member_of(staff, "0788111111")
    eric = member_of(staff, "0788222222", name="Eric Nkusi")
    me = joined(client, grace, "grace")
    expert = verified_nutritionist(joined(client, eric, "eric"))

    q = nutrition.ask(me, "Is ubugali good before training?")
    nutrition.ask(me, "And after?")
    with pytest.raises(InvalidDetails):
        nutrition.ask(me, "A third one this week")
    with pytest.raises(PermissionDenied):
        nutrition.answer(me, q, "I think so")

    nutrition.answer(expert, q, "Eat it two hours before, in a small portion.")
    page = client.get(url("ask_nutritionist", grace)).content.decode()
    assert "two hours before" in page and "Eric Nkusi" in page


# --- Gym buddies and trained together ---------------------------------------------------


def _came(staff, member, at):
    branch = Branch.objects.for_gym(staff.gym).first()
    CheckIn.objects.create(
        gym=staff.gym, member=member, branch=branch, checked_in_at=at, checked_in_on=at.date()
    )


def test_buddies_are_suggested_only_between_people_who_both_opted_in(make_gym, client):
    staff = community_gym(make_gym)
    grace = member_of(staff, "0788111111")
    aline = member_of(staff, "0788333333", name="Aline Uwase")
    me, her = joined(client, grace, "grace"), joined(client, aline, "aline")
    now = timezone.now()
    for days in (2, 4, 6):
        _came(staff, grace, now - timedelta(days=days))
        _came(staff, aline, now - timedelta(days=days, minutes=20))

    nutrition.set_buddy_suggestions(me, True)
    assert nutrition.buddy_suggestions(me, staff.gym) == []  # she has not opted in

    nutrition.set_buddy_suggestions(her, True)
    found = nutrition.buddy_suggestions(me, staff.gym)
    assert [s["profile"].username for s in found] == ["aline"] and found[0]["days"] == 3

    nutrition.set_buddy_suggestions(me, False)
    me.refresh_from_db()
    assert nutrition.buddy_suggestions(me, staff.gym) == []


def test_the_crew_page_marks_who_trained_with_you(make_gym, client):
    staff = community_gym(make_gym)
    grace = member_of(staff, "0788111111")
    aline = member_of(staff, "0788333333", name="Aline Uwase")
    me, her = joined(client, grace, "grace"), joined(client, aline, "aline")
    crew = make_crew(me, her)
    now = timezone.now()
    _came(staff, grace, now - timedelta(days=1))
    _came(staff, aline, now - timedelta(days=1, minutes=10))

    page = client.get(url("crew_detail", grace, crew.public_id)).content.decode()

    assert "Trained together 1 day" in page


# --- Company nutrition talks ----------------------------------------------------------


def test_company_talks_show_on_employee_cards(make_gym, client):
    from apps.corporate import services as corp  # noqa: PLC0415
    from apps.corporate.models import CompanyTalk  # noqa: PLC0415
    from tests.test_corporate_screens import Company, CompanyOfficer  # noqa: F401, PLC0415

    company = Company.objects.create(name="Kigali Bank", code="KB0001")
    owner = make_gym("Officer Home", "0788000777", owner_name="Diane Officer")
    officer = CompanyOfficer.objects.create(company=company, person=owner.person)

    with pytest.raises(InvalidDetails):
        corp.add_talk(
            by=officer,
            title="Old",
            starts_at=timezone.now() - timedelta(days=1),
            place="Room",
            speaker="Nutritionist",
        )
    corp.add_talk(
        by=officer,
        title="Eating well at work",
        starts_at=timezone.now() + timedelta(days=3),
        place="Main room",
        speaker="A verified nutritionist",
    )
    assert [t.title for t in corp.upcoming_talks(company)] == ["Eating well at work"]
    assert CompanyTalk.objects.count() == 1
