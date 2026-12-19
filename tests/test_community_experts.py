"""Verified badges: anybody can post; a professional asks for a badge and staff check it."""

import io

import pytest
from django.core.exceptions import PermissionDenied
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from PIL import Image

from apps.accounts import services as accounts
from apps.audit.models import AuditEntry
from apps.community import experts, posts
from apps.community import services as community
from apps.community.models import ExpertCredential, ExpertStatus, Profile
from apps.members.services import InvalidDetails
from tests.community_support import coach_of, community_gym, into_community, member_of, url
from tests.conftest import TEST_PASSWORD

pytestmark = pytest.mark.django_db


@pytest.fixture
def admin_user():
    return accounts.create_platform_admin(
        full_name="Platform Owner", phone="0788999999", password=TEST_PASSWORD
    )


@pytest.fixture
def alpha(make_gym):
    return community_gym(make_gym)


def P(name) -> Profile:
    return Profile.objects.get(username=name)


def picture() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (60, 40), "white").save(out, format="JPEG")
    return out.getvalue()


def person(alpha, client, phone="0788111111", username="grace"):
    member = member_of(alpha, phone, username.title())
    into_community(client, member, username)
    return member


def ask(username="grace", profession="nutritionist"):
    return experts.apply(P(username), profession=profession, proof=picture(), note="Kigali clinic")


def test_a_member_asks_for_a_badge_and_nothing_shows_until_staff_approve(alpha, client):
    person(alpha, client)

    ask()

    assert ExpertCredential.objects.get().status == ExpertStatus.PENDING
    assert P("grace").verified_as == ""


def test_approving_shows_the_badge_deletes_the_picture_and_is_logged(alpha, admin_user, client):
    member = person(alpha, client)
    credential = ask()

    experts.approve(admin_user, credential)
    credential.refresh_from_db()

    assert credential.status == ExpertStatus.APPROVED and credential.proof is None
    assert credential.decided_by == admin_user.person
    assert P("grace").verified_as == "Nutritionist"
    posts.create_post(P("grace"), kind="tip", topic="nutrition", text="Eat more beans")
    assert "✓ Nutritionist" in client.get(url("home", member)).content.decode()
    assert AuditEntry.objects.filter(action="community.expert_verified", gym__isnull=True).exists()


def test_the_badge_shows_on_every_profile_the_person_has_and_on_later_ones(
    alpha, admin_user, client, add_staff, sign_in
):
    # Eric is a member of the gym and also its coach: two profiles, one person.
    coach = coach_of(add_staff, alpha, "0788333333", "Eric Habimana")
    member = member_of(alpha, "0788333333", "Eric Habimana")
    into_community(client, member, "eric")
    ask("eric", "trainer")
    experts.approve(admin_user, ExpertCredential.objects.get())
    assert P("eric").verified_as == "Personal trainer"

    browser = sign_in(coach)
    browser.get(reverse("community:s_home"))
    browser.post(reverse("community:s_welcome"), {"username": "eric_coach"})

    assert P("eric_coach").verified_as == "Personal trainer"  # a profile made after the approval


def test_refusing_keeps_nothing_and_the_person_may_ask_again(alpha, admin_user, client):
    person(alpha, client)
    credential = ask()

    experts.refuse(admin_user, credential, "The picture is too blurry")
    credential.refresh_from_db()

    assert credential.status == ExpertStatus.REFUSED and credential.proof is None
    assert P("grace").verified_as == ""
    again = ask("grace", "doctor")
    assert again.pk == credential.pk and again.status == ExpertStatus.PENDING
    assert again.reason == "" and again.proof is not None


def test_a_pending_or_verified_person_cannot_ask_twice(alpha, admin_user, client):
    person(alpha, client)
    credential = ask()
    with pytest.raises(InvalidDetails):
        ask()
    experts.approve(admin_user, credential)
    with pytest.raises(InvalidDetails):
        ask()


def test_taking_the_badge_away_clears_it_everywhere(alpha, admin_user, client):
    person(alpha, client)
    credential = ask()
    experts.approve(admin_user, credential)

    experts.revoke(admin_user, credential, "It was not true")

    assert P("grace").verified_as == ""
    credential.refresh_from_db()
    assert credential.status == ExpertStatus.REVOKED and credential.reason == "It was not true"
    assert AuditEntry.objects.filter(action="community.expert_revoked").exists()


def test_a_bad_profession_or_proof_is_refused(alpha, client):
    person(alpha, client)

    with pytest.raises(InvalidDetails):
        experts.apply(P("grace"), profession="astronaut", proof=picture())
    with pytest.raises(InvalidDetails):
        experts.apply(P("grace"), profession="doctor", proof=None)
    with pytest.raises(InvalidDetails):
        experts.apply(P("grace"), profession="doctor", proof=b"not a picture")
    assert not ExpertCredential.objects.exists()


def test_only_platform_staff_decide_and_the_gym_cannot_ask(alpha, client):
    person(alpha, client)
    credential = ask()

    with pytest.raises(PermissionDenied):
        experts.approve(alpha.user, credential)
    with pytest.raises(PermissionDenied):
        experts.waiting(alpha.user)
    with pytest.raises(PermissionDenied):
        experts.apply(community.gym_profile(alpha.gym), profession="doctor", proof=picture())


def test_a_decided_request_cannot_be_decided_again(alpha, admin_user, client):
    person(alpha, client)
    credential = ask()
    experts.approve(admin_user, credential)

    with pytest.raises(InvalidDetails):
        experts.approve(admin_user, credential)
    with pytest.raises(InvalidDetails):
        experts.refuse(admin_user, credential)


def test_the_pages_work_end_to_end(alpha, admin_user, client):
    member = person(alpha, client)
    page = client.get(url("verify", member)).content.decode()
    assert "Verified badge" in page

    sent = client.post(
        url("verify", member),
        {
            "profession": "nutritionist",
            "note": "Kigali clinic",
            "proof": SimpleUploadedFile("p.jpg", picture(), content_type="image/jpeg"),
        },
    )
    assert sent.status_code == 302
    assert "Waiting for a check" in client.get(url("verify", member)).content.decode()

    staff = client.__class__()
    staff.force_login(admin_user)
    credential = ExpertCredential.objects.get()
    assert "Nutritionist" in staff.get(reverse("platformadmin:expert_list")).content.decode()
    proof = staff.get(reverse("platformadmin:expert_proof", args=[credential.pk]))
    assert proof.status_code == 200 and proof["Content-Type"] == "image/jpeg"
    staff.post(reverse("platformadmin:expert_act", args=[credential.pk]), {"action": "approve"})

    assert P("grace").verified_as == "Nutritionist"
    assert staff.get(reverse("platformadmin:expert_proof", args=[credential.pk])).status_code == 404
    assert "You are verified" in client.get(url("verify", member)).content.decode()
    # An ordinary member cannot reach the staff pages.
    other = client.__class__()
    assert other.get(reverse("platformadmin:expert_list")).status_code in (302, 403)
