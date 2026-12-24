"""
How a gym looks: its colour, logo and own photos (decision 0043).

Public pages show them, so the rules that matter are: only the owner changes
them, a colour must carry white writing, nobody reaches another gym's pictures,
and a gym with nothing set still gets a good-looking page.
"""

import io

import pytest
from django.core.exceptions import PermissionDenied
from django.urls import reverse
from PIL import Image

from apps.gyms.models import Role
from apps.members import portal, services
from apps.members.models import GymPhoto
from apps.members.services import InvalidDetails

pytestmark = pytest.mark.django_db


@pytest.fixture
def alpha(make_gym):
    return make_gym("Alpha Fitness", "0788000001", "Aline Uwase")


@pytest.fixture
def bravo(make_gym):
    return make_gym("Bravo Fitness", "0788000002", "Bosco Kamanzi")


def picture(fmt="JPEG", size=(1600, 900), colour=(200, 40, 40)):
    out = io.BytesIO()
    Image.new("RGB", size, colour).save(out, fmt)
    return out.getvalue()


def test_a_gym_with_nothing_set_gets_the_starting_look(alpha):
    brand = portal.brand_for(alpha.gym)

    assert brand.is_default and brand.colour == portal.DEFAULT_BRAND_COLOUR
    assert not brand.has_logo and brand.photos == []


def test_the_owner_chooses_a_colour_and_can_put_the_starting_one_back(alpha):
    portal.save_brand_colour(by=alpha.assignment, colour="#7A1F2B")

    brand = portal.brand_for(alpha.gym)
    assert brand.colour == "#7a1f2b" and not brand.is_default

    portal.save_brand_colour(by=alpha.assignment, colour="")
    assert portal.brand_for(alpha.gym).is_default


def test_a_colour_too_light_for_white_writing_is_refused(alpha):
    for bad in ("#ffee00", "#cccccc", "#ffffff"):
        with pytest.raises(InvalidDetails) as refused:
            portal.save_brand_colour(by=alpha.assignment, colour=bad)
        assert refused.value.reason == "too_light"
    for nonsense in ("red", "#12", "12345g", "javascript:1"):
        with pytest.raises(InvalidDetails):
            portal.save_brand_colour(by=alpha.assignment, colour=nonsense)
    assert portal.brand_for(alpha.gym).is_default


def test_the_logo_is_kept_small_and_a_non_picture_is_refused(alpha):
    portal.save_logo(by=alpha.assignment, data=picture("PNG", size=(2000, 1000)))

    stored = Image.open(io.BytesIO(portal.logo_of(alpha.gym)))
    assert max(stored.size) <= portal.LOGO_SIDE and stored.format == "PNG"
    with pytest.raises(InvalidDetails):
        portal.save_logo(by=alpha.assignment, data=b"this is not a picture")
    portal.remove_logo(by=alpha.assignment)
    assert portal.logo_of(alpha.gym) is None


def test_up_to_five_photos_and_the_first_is_the_cover(alpha):
    first = portal.add_gym_photo(by=alpha.assignment, data=picture())
    for _ in range(4):
        portal.add_gym_photo(by=alpha.assignment, data=picture())

    assert portal.brand_for(alpha.gym).photos[0] == str(first.public_id)
    with pytest.raises(InvalidDetails) as refused:
        portal.add_gym_photo(by=alpha.assignment, data=picture())
    assert refused.value.reason == "too_many"

    portal.remove_gym_photo(by=alpha.assignment, public_id=first.public_id)
    assert len(portal.brand_for(alpha.gym).photos) == 4


def test_only_the_owner_changes_how_the_gym_looks(alpha, add_staff):
    desk = add_staff(alpha.gym, "0788000007", Role.RECEPTIONIST, "Gisele Mugwaneza")

    with pytest.raises(PermissionDenied):
        portal.save_brand_colour(by=desk.assignment, colour="#7a1f2b")
    with pytest.raises(PermissionDenied):
        portal.add_gym_photo(by=desk.assignment, data=picture())
    with pytest.raises(PermissionDenied):
        portal.save_logo(by=desk.assignment, data=picture("PNG"))


def test_the_join_page_uses_the_gyms_colour_logo_and_photos(alpha, client):
    portal.save_brand_colour(by=alpha.assignment, colour="#7a1f2b")
    portal.save_logo(by=alpha.assignment, data=picture("PNG", size=(200, 200)))
    cover = portal.add_gym_photo(by=alpha.assignment, data=picture())
    second = portal.add_gym_photo(by=alpha.assignment, data=picture())
    gym_id = alpha.gym.public_id

    page = client.get(reverse("members:join", args=[gym_id])).content.decode()

    assert "--j-brand: #7a1f2b" in page
    assert reverse("members:join_logo", args=[gym_id]) in page
    assert reverse("members:join_photo", args=[gym_id, cover.public_id]) in page  # the cover
    assert reverse("members:join_photo", args=[gym_id, second.public_id]) in page  # the strip
    assert client.get(reverse("members:join_logo", args=[gym_id])).status_code == 200
    photo = client.get(reverse("members:join_photo", args=[gym_id, cover.public_id]))
    assert photo.status_code == 200 and photo["Content-Type"] == "image/jpeg"


def test_a_gym_without_photos_gets_a_labelled_example_cover(alpha, client):
    page = client.get(reverse("members:join", args=[alpha.gym.public_id])).content.decode()

    assert "Alpha Fitness" in page and "j-cover" in page
    # An example photo fills the cover, and says so (decision 0054).
    assert "is-example" in page and "Example photo" in page
    assert 'class="j-logo"' not in page
    assert client.get(reverse("members:join_logo", args=[alpha.gym.public_id])).status_code == 404


def test_one_gym_cannot_show_another_gyms_photo(alpha, bravo, client):
    photo = portal.add_gym_photo(by=alpha.assignment, data=picture())

    wrong_gym = client.get(
        reverse("members:join_photo", args=[bravo.gym.public_id, photo.public_id])
    )

    assert wrong_gym.status_code == 404
    assert GymPhoto.objects.filter(pk=photo.pk).exists()


def test_the_owner_sets_the_look_from_the_screen(alpha, sign_in):
    client = sign_in(alpha)

    assert "How your gym looks" in client.get(reverse("memberapp:settings")).content.decode()
    client.post(reverse("memberapp:brand_colour_save"), {"brand_colour": "#7a1f2b"})
    too_light = client.post(
        reverse("memberapp:brand_colour_save"), {"brand_colour": "#ffee00"}, follow=True
    )

    assert portal.brand_for(alpha.gym).colour == "#7a1f2b"  # the light one did not replace it
    assert "too light" in too_light.content.decode()


def test_the_welcome_card_wears_the_gyms_colour(alpha, client):
    portal.save_brand_colour(by=alpha.assignment, colour="#7a1f2b")
    gym_service = services.create_service(by=alpha.assignment, name="Gym", price_rwf=5000)
    monthly = services.create_package(
        by=alpha.assignment,
        name="Gym, monthly",
        price_rwf=35000,
        services=[gym_service],
        duration_count=1,
        duration_unit="month",
    )
    signup = services.create_signup(
        alpha.gym, full_name="Grace Kamanzi", phone="0788123456", package=monthly, pay_method="desk"
    )

    page = client.get(
        reverse("members:joined", args=[alpha.gym.public_id, signup.public_id])
    ).content.decode()

    assert "--j-brand: #7a1f2b" in page and "j-member-card" in page
