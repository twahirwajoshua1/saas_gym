"""The member's Book tab: tabs only for what the gym offers, classes bookable in place."""

from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.classes.models import ClassSession, ClassType
from apps.gyms.models import Branch
from apps.memberapp.templatetags.pictures import picture_for
from apps.members import services as members
from apps.modules import services as modules
from apps.modules.catalog import TRAINING_CLASSES
from tests.test_member_home import make_member

pytestmark = pytest.mark.django_db


@pytest.fixture
def alpha(make_gym):
    return make_gym("Alpha Fitness", "0788000001", "Aline Uwase")


@pytest.fixture
def member(alpha):
    return make_member(alpha, "0788111222", "Eric Mugisha")


@pytest.fixture
def token(alpha, member):
    return members.create_card_link(by=alpha.assignment, member=member)


def a_class(gym, name="Yoga flow", days=1, at="18:00", places=10, cancelled=False):
    kind, _ = ClassType.objects.get_or_create(gym=gym, name=name)
    return ClassSession.objects.create(
        gym=gym,
        class_type=kind,
        branch=Branch.objects.for_gym(gym).first(),
        held_on=timezone.localdate() + timedelta(days=days),
        starts_at=at,
        minutes=45,
        places=places,
        cancelled_at=timezone.now() if cancelled else None,
    )


def book_page(client, token, tab=""):
    url = reverse("memberapp:book", args=[token]) + (f"?tab={tab}" if tab else "")
    return client.get(url).content.decode()


def test_only_what_the_gym_offers_gets_a_tab(client, alpha, token):
    page = book_page(client, token)
    assert "Book a session" in page
    assert "?tab=classes" not in page  # classes switched off at this gym

    modules.enable_module(gym=alpha.gym, code=TRAINING_CLASSES)
    page = book_page(client, token)
    assert "?tab=classes" in page and "?tab=trainer" in page


def test_upcoming_classes_leave_out_cancelled_ones(client, alpha, token):
    modules.enable_module(gym=alpha.gym, code=TRAINING_CLASSES)
    a_class(alpha.gym, "Yoga flow")
    a_class(alpha.gym, "Spin", at="07:00", cancelled=True)

    page = book_page(client, token, "classes")

    assert "Yoga flow" in page
    assert "Spin" not in page
    assert "45 min" in page


def test_booking_from_the_book_tab_takes_a_place_and_comes_back(client, alpha, member, token):
    modules.enable_module(gym=alpha.gym, code=TRAINING_CLASSES)
    session = a_class(alpha.gym)

    reply = client.post(
        reverse("memberapp:card_book", args=[token, session.public_id]), {"back": "book"}
    )

    assert reply["Location"].endswith(reverse("memberapp:book", args=[token]) + "?tab=classes")
    assert session.bookings.filter(member=member, cancelled_at__isnull=True).count() == 1
    assert "Booked" in book_page(client, token, "classes")


def test_a_full_class_cannot_be_booked_from_the_tab(client, alpha, token):
    modules.enable_module(gym=alpha.gym, code=TRAINING_CLASSES)
    a_class(alpha.gym, places=0)

    page = book_page(client, token, "classes")

    assert "Full" in page
    assert 'name="back"' not in page


def test_another_gyms_classes_never_show(client, make_gym, alpha, token):
    modules.enable_module(gym=alpha.gym, code=TRAINING_CLASSES)
    beta = make_gym("Beta Gym", "0788000009", "Bea Ingabire")
    a_class(beta.gym, "Secret boxing")

    assert "Secret boxing" not in book_page(client, token, "classes")


@pytest.mark.parametrize(
    "name, kind, picture",
    [
        ("Morning yoga", "class", "yoga"),
        ("Spinning", "class", "spin"),
        ("Zumba", "class", "dance"),
        ("Swimming pool", "place", "pool"),
        ("Something new", "class", "class"),
        ("Yoga Uwase", "trainer", "coach"),  # a trainer's name never picks a sport
    ],
)
def test_each_thing_gets_a_picture_from_its_name(name, kind, picture):
    assert picture_for(name, kind).endswith(f"img/pictures/{picture}.svg")


def test_cancelling_from_the_book_tab_frees_the_place_and_comes_back(client, alpha, member, token):
    modules.enable_module(gym=alpha.gym, code=TRAINING_CLASSES)
    session = a_class(alpha.gym)
    url = reverse("memberapp:card_book", args=[token, session.public_id])
    client.post(url, {"back": "book"})
    assert "Cancel booking" in book_page(client, token, "classes")

    reply = client.post(url, {"back": "book", "give_up": "yes"})

    assert reply["Location"].endswith(reverse("memberapp:book", args=[token]) + "?tab=classes")
    assert session.bookings.filter(member=member, cancelled_at__isnull=True).count() == 0
    assert "Cancel booking" not in book_page(client, token, "classes")
