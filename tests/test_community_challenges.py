"""Community, stage 3: challenges, coach verification, witnessing, view counts."""

from datetime import timedelta

import pytest
from django.core.exceptions import PermissionDenied
from django.urls import reverse
from django.utils import timezone

from apps.community import challenges, posts
from apps.community.models import Notification, PostView, Profile
from apps.members.services import InvalidDetails
from tests.community_support import coach_of, community_gym, into_community, member_of, url

pytestmark = pytest.mark.django_db


@pytest.fixture
def alpha(make_gym):
    return community_gym(make_gym)


@pytest.fixture
def bravo(make_gym):
    return community_gym(make_gym, "Bravo Fitness", "0788000002")


def profile_of(name) -> Profile:
    return Profile.objects.get(username=name)


def make_member(staff, client, phone, username, name="Grace Kamanzi"):
    member = member_of(staff, phone, name)
    into_community(client, member, username)
    return member


def make_coach(add_staff, sign_in, staff, phone, username):
    trainer = coach_of(add_staff, staff, phone, username)
    client = sign_in(trainer)
    client.get(reverse("community:s_home"))
    client.post(reverse("community:s_welcome"), {"username": username})
    return trainer


def start(profile, unit="reps", better=True, **extra):
    return challenges.create_challenge(
        profile, topic="training", text="Most push-ups", unit=unit, higher_is_better=better, **extra
    )


def enter(profile, challenge, result, text="x"):
    return challenges.enter_challenge(profile, challenge, result=result, text=text)


# --- The leaderboard ---


def test_higher_is_better_puts_the_biggest_number_first(alpha, client):
    make_member(alpha, client, "0788111111", "grace")
    make_member(alpha, client, "0788111112", "peter", "Peter N")
    challenge = start(profile_of("grace"))
    enter(profile_of("grace"), challenge, "30")
    enter(profile_of("peter"), challenge, "45")

    order = [e.result for e in challenges.leaderboard(challenge)]

    assert order == [45, 30]


def test_lower_is_better_puts_the_smallest_number_first(alpha, client):
    make_member(alpha, client, "0788111111", "grace")
    make_member(alpha, client, "0788111112", "peter", "Peter N")
    challenge = start(profile_of("grace"), unit="seconds", better=False)
    enter(profile_of("grace"), challenge, "90")
    enter(profile_of("peter"), challenge, "62.5")

    assert [float(e.result) for e in challenges.leaderboard(challenge)] == [62.5, 90.0]


def test_verified_entries_come_first_then_the_rest_by_result(alpha, client, add_staff, sign_in):
    make_member(alpha, client, "0788111111", "grace")
    make_member(alpha, client, "0788111112", "peter", "Peter N")
    trainer = make_coach(add_staff, sign_in, alpha, "0788333333", "coach_eric")
    challenge = start(profile_of("grace"))
    low = enter(profile_of("grace"), challenge, "20")
    enter(profile_of("peter"), challenge, "50")

    challenges.verify(profile_of("coach_eric"), low, gym=trainer.gym)

    assert [float(e.result) for e in challenges.leaderboard(challenge)] == [20.0, 50.0]


def test_a_challenge_that_has_ended_takes_no_more_entries(alpha, client):
    make_member(alpha, client, "0788111111", "grace")
    challenge = start(profile_of("grace"))
    challenge.ends_on = timezone.localdate() - timedelta(days=1)
    challenge.save(update_fields=["ends_on"])

    with pytest.raises(InvalidDetails):
        enter(profile_of("grace"), challenge, "10")


def test_a_result_must_be_a_sensible_number(alpha, client):
    make_member(alpha, client, "0788111111", "grace")
    challenge = start(profile_of("grace"))
    for bad in ("abc", "-3", "99999999999", "nan"):
        with pytest.raises(InvalidDetails):
            enter(profile_of("grace"), challenge, bad)


def test_a_challenge_page_shows_the_board_and_never_a_phone(alpha, client):
    member = make_member(alpha, client, "0788111111", "grace")
    challenge = start(profile_of("grace"))
    enter(profile_of("grace"), challenge, "30")

    page = client.get(url("post", member, challenge.public_id)).content.decode()

    assert "Leaderboard" in page and "@grace" in page and "0788111111" not in page


# --- Verifying ---


def test_a_coach_verifies_someone_from_their_gym_and_the_badge_shows(
    alpha, client, add_staff, sign_in
):
    member = make_member(alpha, client, "0788111111", "grace")
    trainer = make_coach(add_staff, sign_in, alpha, "0788333333", "coach_eric")
    record = posts.create_post(
        profile_of("grace"), kind="record", topic="training", text="Deadlift"
    )

    challenges.verify(profile_of("coach_eric"), record, gym=trainer.gym)

    page = client.get(url("post", member, record.public_id)).content.decode()
    assert "Verified by @coach_eric" in page
    assert alpha.gym.name not in page  # the gym is never named
    assert Notification.objects.filter(recipient=profile_of("grace"), kind="verified").exists()


def test_a_coach_cannot_verify_a_member_of_another_gym(alpha, bravo, client, add_staff, sign_in):
    make_member(bravo, client, "0788111111", "stranger")
    trainer = make_coach(add_staff, sign_in, alpha, "0788333333", "coach_eric")
    record = posts.create_post(profile_of("stranger"), kind="record", topic="training", text="Run")

    with pytest.raises(PermissionDenied):
        challenges.verify(profile_of("coach_eric"), record, gym=trainer.gym)


def test_a_member_cannot_verify(alpha, client):
    make_member(alpha, client, "0788111111", "grace")
    make_member(alpha, client, "0788111112", "peter", "Peter N")
    record = posts.create_post(profile_of("grace"), kind="record", topic="training", text="Run")

    with pytest.raises(PermissionDenied):
        challenges.verify(profile_of("peter"), record, gym=alpha.gym)


def test_only_records_and_entries_can_be_verified(alpha, client, add_staff, sign_in):
    make_member(alpha, client, "0788111111", "grace")
    trainer = make_coach(add_staff, sign_in, alpha, "0788333333", "coach_eric")
    tip = posts.create_post(profile_of("grace"), kind="tip", topic="training", text="Stretch")

    with pytest.raises(InvalidDetails):
        challenges.verify(profile_of("coach_eric"), tip, gym=trainer.gym)


def test_withdrawing_removes_the_badge(alpha, client, add_staff, sign_in):
    member = make_member(alpha, client, "0788111111", "grace")
    trainer = make_coach(add_staff, sign_in, alpha, "0788333333", "coach_eric")
    record = posts.create_post(
        profile_of("grace"), kind="record", topic="training", text="Deadlift"
    )
    challenges.verify(profile_of("coach_eric"), record, gym=trainer.gym)

    challenges.withdraw(profile_of("coach_eric"), record, gym=trainer.gym)

    page = client.get(url("post", member, record.public_id)).content.decode()
    assert "Verified by" not in page


def test_verifying_works_through_the_coach_pages(alpha, client, add_staff, sign_in):
    member = make_member(alpha, client, "0788111111", "grace")
    trainer = make_coach(add_staff, sign_in, alpha, "0788333333", "coach_eric")
    record = posts.create_post(
        profile_of("grace"), kind="record", topic="training", text="Deadlift"
    )
    coach_client = sign_in(trainer)

    coach_client.post(reverse("community:s_post_verify", args=[record.public_id]))

    assert (
        "Verified by @coach_eric"
        in client.get(url("post", member, record.public_id)).content.decode()
    )


# --- Asking a coach to witness ---


def test_a_member_asks_a_coach_at_their_gym_and_the_coach_is_notified(
    alpha, client, add_staff, sign_in
):
    make_member(alpha, client, "0788111111", "grace")
    make_coach(add_staff, sign_in, alpha, "0788333333", "coach_eric")
    challenge = start(profile_of("grace"))

    challenges.request_witness(profile_of("grace"), profile_of("coach_eric"), challenge)
    challenges.request_witness(profile_of("grace"), profile_of("coach_eric"), challenge)

    assert challenges.witness_requests_for(profile_of("coach_eric")).count() == 1  # one pending
    assert Notification.objects.filter(recipient=profile_of("coach_eric")).count() == 1


def test_a_member_cannot_ask_a_coach_from_another_gym(alpha, bravo, client, add_staff, sign_in):
    make_member(alpha, client, "0788111111", "grace")
    make_coach(add_staff, sign_in, bravo, "0788333333", "far_coach")
    challenge = start(profile_of("grace"))

    with pytest.raises(InvalidDetails):
        challenges.request_witness(profile_of("grace"), profile_of("far_coach"), challenge)


def test_verifying_closes_the_pending_request(alpha, client, add_staff, sign_in):
    make_member(alpha, client, "0788111111", "grace")
    trainer = make_coach(add_staff, sign_in, alpha, "0788333333", "coach_eric")
    challenge = start(profile_of("grace"))
    entry = enter(profile_of("grace"), challenge, "30")
    challenges.request_witness(profile_of("grace"), profile_of("coach_eric"), challenge)

    challenges.verify(profile_of("coach_eric"), entry, gym=trainer.gym)

    assert challenges.witness_requests_for(profile_of("coach_eric")).count() == 0


def test_a_member_under_18_without_consent_cannot_start_or_enter(alpha, client):
    from tests.community_support import TEEN

    member_of(alpha, "0788111111", "Teen T", born=TEEN)
    # The teenager can open the community, but not take part.
    from apps.members.models import Member

    teen = Member.objects.for_gym(alpha.gym).get()
    client.get(url("home", teen))
    client.post(url("welcome", teen), {"username": "teen_t"})
    with pytest.raises(PermissionDenied):
        start(profile_of("teen_t"))


# --- Counting views ---


def test_views_are_counted_once_per_person_and_show_no_names(alpha, client, add_staff, sign_in):
    grace = make_member(alpha, client, "0788111111", "grace")
    make_member(alpha, client, "0788111112", "peter", "Peter N")
    make_coach(add_staff, sign_in, alpha, "0788333333", "coach_eric")
    tutorial = posts.create_post(
        profile_of("coach_eric"), kind="tutorial", topic="training", text="Squat form"
    )

    client.get(url("post", grace, tutorial.public_id))
    client.get(url("post", grace, tutorial.public_id))
    challenges.record_view(profile_of("grace"), tutorial, "finished")
    challenges.record_view(profile_of("peter"), tutorial, "done")

    row = challenges.own_figures(profile_of("coach_eric"))[0]
    assert (row.opened, row.finished, row.done) == (2, 1, 1)


def test_the_figures_page_shows_counts_and_never_a_username(alpha, client, add_staff, sign_in):
    grace = make_member(alpha, client, "0788111111", "grace")
    trainer = make_coach(add_staff, sign_in, alpha, "0788333333", "coach_eric")
    tutorial = posts.create_post(
        profile_of("coach_eric"), kind="tutorial", topic="training", text="Squat form"
    )
    client.get(url("post", grace, tutorial.public_id))
    coach_client = sign_in(trainer)

    page = coach_client.get(reverse("community:s_stats")).content.decode()

    assert "opened 1" in page and "grace" not in page


def test_an_owner_sees_only_the_coaches_of_their_own_gym(alpha, bravo, client, add_staff, sign_in):
    make_coach(add_staff, sign_in, alpha, "0788333333", "coach_eric")
    make_coach(add_staff, sign_in, bravo, "0788333334", "far_coach")
    posts.create_post(profile_of("coach_eric"), kind="tip", topic="training", text="Near tip")
    posts.create_post(profile_of("far_coach"), kind="tip", topic="training", text="Far tip")

    rows = challenges.gym_trainer_figures(alpha.assignment)

    assert [r.text for r in rows] == ["Near tip"]


def test_a_receptionist_cannot_read_the_figures(alpha, add_staff):
    from apps.gyms.models import Role

    desk = add_staff(alpha.gym, "0788444444", Role.RECEPTIONIST)
    with pytest.raises(PermissionDenied):
        challenges.gym_trainer_figures(desk.assignment)


def test_old_views_lose_their_names_but_the_counts_stay(alpha, client):
    grace = make_member(alpha, client, "0788111111", "grace")
    tip = posts.create_post(profile_of("grace"), kind="tip", topic="training", text="Stretch")
    challenges.record_view(profile_of("grace"), tip, "opened")
    PostView.objects.update(opened_at=timezone.now() - timedelta(days=400))
    challenges.record_view(
        profile_of("grace"),
        posts.create_post(profile_of("grace"), kind="tip", topic="training", text="Fresh"),
        "opened",
    )

    forgotten = challenges.forget_old_views()

    assert forgotten == 1
    assert PostView.objects.count() == 2
    assert PostView.objects.filter(profile__isnull=True).count() == 1
    assert grace  # the member is untouched


def test_the_notifications_page_lists_and_marks_read(alpha, client, add_staff, sign_in):
    grace = make_member(alpha, client, "0788111111", "grace")
    trainer = make_coach(add_staff, sign_in, alpha, "0788333333", "coach_eric")
    record = posts.create_post(profile_of("grace"), kind="record", topic="training", text="Run")
    challenges.verify(profile_of("coach_eric"), record, gym=trainer.gym)

    first = client.get(url("notifications", grace)).content.decode()
    second = client.get(url("notifications", grace)).content.decode()

    assert "@coach_eric verified your post." in first and "New" in first
    assert "New" not in second


def test_the_owners_page_shows_counts_for_their_gym_only_and_no_names(
    alpha, bravo, client, add_staff, sign_in
):
    from django.test import Client

    grace = make_member(alpha, client, "0788111111", "grace")
    make_coach(add_staff, sign_in, alpha, "0788333333", "coach_eric")
    make_coach(add_staff, sign_in, bravo, "0788333334", "far_coach")
    near = posts.create_post(
        profile_of("coach_eric"), kind="tutorial", topic="training", text="Near tutorial"
    )
    posts.create_post(profile_of("far_coach"), kind="tip", topic="training", text="Far tip")
    client.get(url("post", grace, near.public_id))

    owner = Client()
    owner.force_login(alpha.user)
    owner.get(reverse("gyms:enter"))
    page = owner.get(reverse("dashboard:community")).content.decode()

    assert "Near tutorial" in page and "Far tip" not in page
    assert "grace" not in page and "coach_eric" not in page
