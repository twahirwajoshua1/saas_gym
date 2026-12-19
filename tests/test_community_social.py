"""Community, stage 4: crews, meet-ups, messages, notifications."""

from datetime import timedelta

import pytest
from django.core.exceptions import PermissionDenied
from django.urls import reverse
from django.utils import timezone

from apps.community import posts, social
from apps.community.models import Message, Notification, Profile
from apps.members.models import Member
from apps.members.services import InvalidDetails
from tests.community_support import TEEN, coach_of, community_gym, into_community, member_of, url

pytestmark = pytest.mark.django_db


@pytest.fixture
def alpha(make_gym):
    return community_gym(make_gym)


@pytest.fixture
def bravo(make_gym):
    return community_gym(make_gym, "Bravo Fitness", "0788000002")


def P(name) -> Profile:
    return Profile.objects.get(username=name)


def person(staff, client, phone, username, name="Some Member", **extra):
    member = member_of(staff, phone, name, **extra)
    into_community(client, member, username)
    return member


def soon():
    return timezone.now() + timedelta(days=2)


def make_crew(a, b):
    social.request_crew(P(a), P(b))
    social.accept_crew(P(b), P(a))


# --- Crew ---


def test_a_crew_request_is_accepted_and_both_see_each_other(alpha, client):
    person(alpha, client, "0788111111", "grace")
    person(alpha, client, "0788111112", "peter")

    social.request_crew(P("grace"), P("peter"))
    assert social.crew_state(P("grace"), P("peter")) == "sent"
    assert social.crew_state(P("peter"), P("grace")) == "received"
    assert Notification.objects.filter(recipient=P("peter"), kind="crew_request").exists()

    social.accept_crew(P("peter"), P("grace"))

    assert social.crew_state(P("grace"), P("peter")) == "crew"
    assert social.crew_state(P("peter"), P("grace")) == "crew"
    assert Notification.objects.filter(recipient=P("grace"), kind="crew_accepted").exists()


def test_declining_or_removing_ends_the_link(alpha, client):
    person(alpha, client, "0788111111", "grace")
    person(alpha, client, "0788111112", "peter")
    make_crew("grace", "peter")

    social.decline_crew(P("peter"), P("grace"))

    assert social.crew_state(P("grace"), P("peter")) == "none"


def test_the_22nd_crew_member_is_refused_on_both_sides(alpha, client):
    person(alpha, client, "0788111111", "grace")
    for n in range(21):
        person(alpha, client, f"07882{n:05d}", f"friend{n:02d}")
        make_crew("grace", f"friend{n:02d}")
    person(alpha, client, "0788999999", "latecomer")

    with pytest.raises(InvalidDetails):
        social.request_crew(P("grace"), P("latecomer"))  # I am full
    with pytest.raises(InvalidDetails):
        social.request_crew(P("latecomer"), P("grace"))  # they are full


def test_accepting_is_refused_if_my_crew_filled_up_meanwhile(alpha, client):
    person(alpha, client, "0788111111", "grace")
    person(alpha, client, "0788111112", "late")
    social.request_crew(P("late"), P("grace"))
    for n in range(21):
        person(alpha, client, f"07883{n:05d}", f"pal{n:02d}")
        make_crew("grace", f"pal{n:02d}")

    with pytest.raises(InvalidDetails):
        social.accept_crew(P("grace"), P("late"))


def test_the_following_feed_includes_my_crew(alpha, client):
    grace = person(alpha, client, "0788111111", "grace")
    person(alpha, client, "0788111112", "peter")
    make_crew("grace", "peter")
    posts.create_post(P("peter"), kind="tip", topic="training", text="Crew tip")

    page = client.get(url("home", grace) + "?feed=following").content.decode()

    assert "Crew tip" in page


def test_crew_pages_work(alpha, client):
    grace = person(alpha, client, "0788111111", "grace")
    person(alpha, client, "0788111112", "peter")
    social.request_crew(P("peter"), P("grace"))

    assert "@peter" in client.get(url("crew", grace)).content.decode()
    client.post(url("crew_answer", grace, "peter"), {"answer": "accept"})
    assert social.crew_state(P("grace"), P("peter")) == "crew"


# --- Meet-ups ---


def test_meetup_join_and_leave_across_gyms(alpha, bravo, client):
    person(alpha, client, "0788111111", "grace")
    person(bravo, client, "0788111112", "stranger")
    meetup = social.create_meetup(
        P("grace"), topic="training", text="Run", starts_at=soon(), place="Kimihurura roundabout"
    )

    social.join_meetup(P("stranger"), meetup, "I bring water")
    assert social.has_joined(P("stranger"), meetup)
    social.leave_meetup(P("stranger"), meetup)

    assert not social.has_joined(P("stranger"), meetup)


def test_a_meetup_needs_a_place_and_a_future_time(alpha, client):
    person(alpha, client, "0788111111", "grace")
    with pytest.raises(InvalidDetails):
        social.create_meetup(P("grace"), topic="training", text="", starts_at=soon(), place=" ")
    with pytest.raises(InvalidDetails):
        social.create_meetup(
            P("grace"),
            topic="training",
            text="",
            starts_at=timezone.now() - timedelta(hours=1),
            place="Here",
        )


def test_a_join_note_is_limited_to_100_characters_and_a_past_meetup_cannot_be_joined(alpha, client):
    person(alpha, client, "0788111111", "grace")
    person(alpha, client, "0788111112", "peter")
    meetup = social.create_meetup(
        P("grace"), topic="training", text="", starts_at=soon(), place="Here"
    )
    with pytest.raises(InvalidDetails):
        social.join_meetup(P("peter"), meetup, "x" * 101)
    meetup.starts_at = timezone.now() - timedelta(minutes=1)
    meetup.save(update_fields=["starts_at"])
    with pytest.raises(InvalidDetails):
        social.join_meetup(P("peter"), meetup)


def test_a_new_meetup_notifies_crew_and_followers_only(alpha, client, add_staff, sign_in):
    person(alpha, client, "0788111111", "grace")
    person(alpha, client, "0788111112", "peter")
    person(alpha, client, "0788111113", "outsider")
    make_crew("grace", "peter")

    social.create_meetup(P("grace"), topic="training", text="", starts_at=soon(), place="Here")

    assert Notification.objects.filter(recipient=P("peter"), kind="meetup").exists()
    assert not Notification.objects.filter(recipient=P("outsider"), kind="meetup").exists()


def test_a_meetup_page_shows_the_joiners(alpha, client):
    grace = person(alpha, client, "0788111111", "grace")
    meetup = social.create_meetup(
        P("grace"), topic="training", text="Run", starts_at=soon(), place="Nyarutarama"
    )
    social.join_meetup(P("grace"), meetup, "ready")

    page = client.get(url("post", grace, meetup.public_id)).content.decode()

    assert "Nyarutarama" in page and "1 person is in" in page and "ready" in page


def test_under_18_without_consent_cannot_join_or_message_or_ask_for_crew(alpha, client):
    person(alpha, client, "0788111111", "grace")
    person(alpha, client, "0788111112", "teen_t", "Teen", born=TEEN)
    meetup = social.create_meetup(
        P("grace"), topic="training", text="", starts_at=soon(), place="Here"
    )

    with pytest.raises(PermissionDenied):
        social.join_meetup(P("teen_t"), meetup)
    with pytest.raises(PermissionDenied):
        social.send_message(P("teen_t"), P("grace"), "hi")
    with pytest.raises(PermissionDenied):
        social.request_crew(P("teen_t"), P("grace"))


# --- Messages ---


def test_crew_members_message_freely(alpha, client):
    person(alpha, client, "0788111111", "grace")
    person(alpha, client, "0788111112", "peter")
    make_crew("grace", "peter")

    for _ in range(3):
        social.send_message(P("grace"), P("peter"), "hello")

    assert Message.objects.count() == 3
    assert Notification.objects.filter(recipient=P("peter"), kind="message").count() == 3


def test_a_stranger_can_send_exactly_one_request(alpha, client):
    person(alpha, client, "0788111111", "grace")
    person(alpha, client, "0788111112", "stranger")

    social.send_message(P("stranger"), P("grace"), "How did you gain that?")
    with pytest.raises(InvalidDetails):
        social.send_message(P("stranger"), P("grace"), "Hello?")

    assert Message.objects.count() == 1
    assert Notification.objects.filter(recipient=P("grace"), kind="request").exists()


def test_accepting_opens_the_conversation_for_both(alpha, client):
    person(alpha, client, "0788111111", "grace")
    person(alpha, client, "0788111112", "stranger")
    social.send_message(P("stranger"), P("grace"), "Hi")

    social.answer_request(P("grace"), P("stranger"), accept=True)
    social.send_message(P("stranger"), P("grace"), "Thanks")
    social.send_message(P("grace"), P("stranger"), "Sure")

    assert Message.objects.count() == 3


def test_replying_to_a_request_accepts_it(alpha, client):
    person(alpha, client, "0788111111", "grace")
    person(alpha, client, "0788111112", "stranger")
    social.send_message(P("stranger"), P("grace"), "Hi")

    social.send_message(P("grace"), P("stranger"), "Hello")
    social.send_message(P("stranger"), P("grace"), "Great")

    assert Message.objects.count() == 3


def test_ignoring_is_silent_and_blocks_more_messages(alpha, client):
    person(alpha, client, "0788111111", "grace")
    person(alpha, client, "0788111112", "stranger")
    social.send_message(P("stranger"), P("grace"), "Hi")

    social.answer_request(P("grace"), P("stranger"), accept=False)

    with pytest.raises(InvalidDetails):
        social.send_message(P("stranger"), P("grace"), "Please?")
    assert not Notification.objects.filter(recipient=P("stranger")).exists()  # never told
    assert social.inbox(P("grace"))["requests"] == []


def test_messages_have_a_limit_and_a_sender_cannot_write_to_themselves(alpha, client):
    person(alpha, client, "0788111111", "grace")
    person(alpha, client, "0788111112", "peter")
    make_crew("grace", "peter")
    with pytest.raises(InvalidDetails):
        social.send_message(P("grace"), P("peter"), "x" * 1001)
    with pytest.raises(InvalidDetails):
        social.send_message(P("grace"), P("peter"), "   ")
    with pytest.raises(InvalidDetails):
        social.send_message(P("grace"), P("grace"), "me")


def test_removing_a_crew_member_keeps_the_old_messages(alpha, client):
    person(alpha, client, "0788111111", "grace")
    person(alpha, client, "0788111112", "peter")
    make_crew("grace", "peter")
    social.send_message(P("grace"), P("peter"), "hello")

    social.decline_crew(P("grace"), P("peter"))

    assert Message.objects.count() == 1


def test_the_message_pages_work_and_refresh_every_10_seconds(alpha, client):
    grace = person(alpha, client, "0788111111", "grace")
    person(alpha, client, "0788111112", "peter")
    make_crew("grace", "peter")
    social.send_message(P("peter"), P("grace"), "Are you coming?")

    inbox = client.get(url("inbox", grace)).content.decode()
    thread_page = client.get(url("thread", grace, "peter")).content.decode()
    client.post(url("thread", grace, "peter"), {"text": "Yes"})

    assert "@peter" in inbox and "Are you coming?" in thread_page
    assert 'http-equiv="refresh" content="10"' in thread_page
    assert Message.objects.filter(sender=P("grace"), text="Yes").exists()
    assert Message.objects.filter(recipient=P("grace"), read_at__isnull=False).exists()


def test_notifications_are_visible_only_to_their_recipient(alpha, client):
    grace = person(alpha, client, "0788111111", "grace")
    peter = person(alpha, client, "0788111112", "peter")
    social.request_crew(P("peter"), P("grace"))

    other_client = client.__class__()
    mine = client.get(url("notifications", grace)).content.decode()
    theirs = other_client.get(url("notifications", peter)).content.decode()

    assert "@peter would like to join your crew." in mine
    assert "would like to join your crew" not in theirs
    assert Member.objects.count() == 2


def test_a_coach_follower_hears_about_a_coach_meetup(alpha, client, add_staff, sign_in):
    person(alpha, client, "0788111111", "grace")
    trainer = coach_of(add_staff, alpha, "0788333333", "coach_eric")
    coach_client = sign_in(trainer)
    coach_client.get(reverse("community:s_home"))
    coach_client.post(reverse("community:s_welcome"), {"username": "coach_eric"})
    posts.set_follow(P("grace"), P("coach_eric"), True)

    social.create_meetup(P("coach_eric"), topic="training", text="", starts_at=soon(), place="Gym")

    assert Notification.objects.filter(recipient=P("grace"), kind="meetup").exists()


def test_upcoming_meetups_come_first_in_the_following_feed(alpha, client):
    grace = person(alpha, client, "0788111111", "grace")
    person(alpha, client, "0788111112", "peter")
    make_crew("grace", "peter")
    social.create_meetup(
        P("peter"), topic="training", text="Old news meetup", starts_at=soon(), place="X"
    )
    posts.create_post(P("peter"), kind="tip", topic="training", text="Newer tip")

    page = client.get(url("home", grace) + "?feed=following").content.decode()

    assert page.index("Old news meetup") < page.index("Newer tip")
