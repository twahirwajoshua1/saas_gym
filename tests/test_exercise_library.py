"""The exercise library (question 40): written by the platform team; plans pick from it."""

import io

import pytest
from django.core.exceptions import PermissionDenied
from django.urls import reverse
from PIL import Image

from apps.accounts.models import User
from apps.members.services import InvalidDetails
from apps.training import services as training
from apps.training.models import Exercise, PlanExercise
from tests.community_support import community_gym, member_of

pytestmark = pytest.mark.django_db


@pytest.fixture
def team(make_gym):
    staff = make_gym("Platform Home", "0788000099", owner_name="Platform Admin")
    User.objects.filter(pk=staff.user.pk).update(is_staff=True)
    return User.objects.get(pk=staff.user.pk)


def png() -> bytes:
    data = io.BytesIO()
    Image.new("RGB", (800, 600), (31, 79, 216)).save(data, "PNG")
    return data.getvalue()


def test_only_the_platform_team_writes_the_library(make_gym, team):
    owner = make_gym("Alpha Fitness", "0788000001")
    with pytest.raises(PermissionDenied):
        training.save_exercise(user=owner.user, name="Squat", muscle_group="legs")
    squat = training.save_exercise(
        user=team, name="Goblet squat", muscle_group="legs", equipment="Dumbbell", picture=png()
    )
    assert bytes(squat.picture)[:2] == b"\xff\xd8"  # stored as a small JPEG
    with pytest.raises(InvalidDetails):
        training.save_exercise(user=team, name="goblet SQUAT", muscle_group="legs")
    with pytest.raises(InvalidDetails):
        training.save_exercise(
            user=team, name="Bad", muscle_group="legs", picture=b"<svg onload=x>"
        )


def test_a_plan_picks_from_the_library_or_keeps_its_own_words(make_gym, team, client):
    staff = community_gym(make_gym)
    grace = member_of(staff, "0788111111")
    squat = training.save_exercise(user=team, name="Goblet squat", muscle_group="legs")

    page = client.get(reverse("memberapp:plan_new", args=[grace.card_token])).content.decode()
    assert "Goblet squat" in page  # offered as a suggestion

    training.save_plan(
        member=grace,
        name="Legs",
        exercises=[{"name": "goblet squat"}, {"name": "Grandma's stairs"}],
    )
    rows = list(PlanExercise.objects.order_by("position"))
    assert rows[0].exercise == squat and rows[1].exercise is None


def test_members_browse_the_library_by_muscle_group(make_gym, team, client):
    staff = community_gym(make_gym)
    grace = member_of(staff, "0788111111")
    training.save_exercise(user=team, name="Push-up", muscle_group="chest", how_to="Hands under")
    training.save_exercise(user=team, name="Plank", muscle_group="core")
    off = training.save_exercise(user=team, name="Old one", muscle_group="core")
    training.switch_exercise(user=team, exercise=off, on=False)

    url = reverse("memberapp:exercises", args=[grace.card_token])
    chest = client.get(url, {"group": "chest"}).content.decode()
    everything = client.get(url).content.decode()

    assert "Push-up" in chest and "Plank" not in chest
    assert "Plank" in everything and "Old one" not in everything
    assert Exercise.objects.count() == 3
