"""The member's Train tab: start a workout, plans with the last day done, log an activity."""

from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.memberapp.templatetags.pictures import picture_for
from apps.members import services as members
from apps.training import services as training
from apps.training.models import WorkoutSession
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


def train_page(client, token, query=""):
    return client.get(reverse("memberapp:train", args=[token]) + query).content.decode()


def push_day(member):
    return training.save_plan(
        member=member,
        name="Push day",
        exercises=[{"name": "Bench press", "sets": 3, "reps": 10}, {"name": "Dips"}],
    )


def test_a_plan_shows_its_exercises_and_the_last_day_it_was_done(client, member, token):
    plan = push_day(member)
    assert "Not done yet" in train_page(client, token)

    WorkoutSession.objects.create(
        gym=member.gym, member=member, plan=plan, started_at=timezone.now() - timedelta(days=8)
    )
    latest = WorkoutSession.objects.create(
        gym=member.gym, member=member, plan=plan, started_at=timezone.now() - timedelta(days=2)
    )

    page = train_page(client, token)
    assert "2 exercises" in page
    assert f"Last done {timezone.localtime(latest.started_at):%a %-d %b}" in page


def test_last_done_counts_only_this_members_workouts(make_gym, member):
    plan = push_day(member)
    beta = make_gym("Beta Gym", "0788000009", "Bea Ingabire")
    other = make_member(beta, "0788333444", "Other Person")
    WorkoutSession.objects.create(gym=other.gym, member=other, plan=None)

    assert training.last_done_by_plan(member) == {}
    assert plan.id not in training.last_done_by_plan(other)


def test_start_workout_opens_a_workout_and_then_offers_to_continue(client, member, token):
    assert "Start workout" in train_page(client, token)

    client.post(reverse("memberapp:workout_start", args=[token]))

    page = train_page(client, token)
    assert "Continue workout" in page
    assert "Start workout" not in page


def test_an_activity_tile_opens_its_form(client, token):
    page = train_page(client, token, "?kind=run")

    assert 'name="kind" value="run"' in page
    assert "Distance in km" in page
    assert 'name="kind" value="run"' not in train_page(client, token)  # no tile chosen


def test_activity_tiles_get_their_own_pictures():
    assert picture_for("run", "other").endswith("run.svg")
    assert picture_for("swim", "other").endswith("pool.svg")
    assert picture_for("bike", "other").endswith("spin.svg")
