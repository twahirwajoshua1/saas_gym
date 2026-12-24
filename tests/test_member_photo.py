"""Members send their own photo; the desk checks it is them before it is used (question 14)."""

import io

import pytest
from django.urls import reverse
from PIL import Image

from apps.members import portal
from apps.members.models import MemberPhoto, PhotoChangeRequest, PortalSettings
from tests.community_support import community_gym, member_of

pytestmark = pytest.mark.django_db


def picture() -> io.BytesIO:
    data = io.BytesIO()
    Image.new("RGB", (400, 400), (141, 90, 59)).save(data, "JPEG")
    data.seek(0)
    data.name = "me.jpg"
    return data


@pytest.fixture
def setup(make_gym):
    staff = community_gym(make_gym)
    portal.settings_for(staff.gym)  # makes the gym's settings row
    PortalSettings.objects.filter(gym=staff.gym).update(photos_on=True)
    return staff, member_of(staff, "0788111111")


def send(client, member):
    return client.post(
        reverse("memberapp:profile", args=[member.card_token]),
        {"action": "photo", "photo": picture()},
        follow=True,
    )


def test_a_sent_photo_waits_for_the_desk(setup, client, sign_in):
    staff, grace = setup
    page = send(client, grace).content.decode()

    assert "checks it is you" in page
    assert not MemberPhoto.objects.filter(member=grace).exists()  # not used yet
    desk = sign_in(staff).get(reverse("frontdesk:desk")).content.decode()
    assert "New photo" in desk and grace.full_name in desk


def test_the_desk_uses_it_only_when_it_is_them(setup, client, sign_in):
    staff, grace = setup
    send(client, grace)
    row = PhotoChangeRequest.objects.get(member=grace)

    sign_in(staff).post(
        reverse("memberapp:request_done", args=["photo", row.public_id]), {"answer": "accept"}
    )

    assert MemberPhoto.objects.filter(member=grace).exists()


def test_not_them_leaves_the_old_photo(setup, client, sign_in):
    staff, grace = setup
    send(client, grace)
    row = PhotoChangeRequest.objects.get(member=grace)

    sign_in(staff).post(
        reverse("memberapp:request_done", args=["photo", row.public_id]), {"answer": "refuse"}
    )

    row.refresh_from_db()
    assert row.handled_at is not None and not row.done
    assert not MemberPhoto.objects.filter(member=grace).exists()


def test_a_file_that_is_not_a_picture_is_refused(setup, client):
    _staff, grace = setup
    junk = io.BytesIO(b"not a picture")
    junk.name = "x.jpg"
    page = client.post(
        reverse("memberapp:profile", args=[grace.card_token]),
        {"action": "photo", "photo": junk},
        follow=True,
    ).content.decode()
    assert "not a picture" in page and not PhotoChangeRequest.objects.exists()
