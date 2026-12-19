"""Community, stage 4: crews, meet-ups, messages, notifications."""

from datetime import timedelta

import pytest
from django.core.exceptions import PermissionDenied
from django.urls import reverse
from django.utils import timezone

from apps.community import posts, social
from apps.community.models import Crew, CrewInvite, Message, Notification, Profile
from apps.members.models import Member
from apps.members.services import InvalidDetails
from tests.community_support import TEEN, coach_of, community_gym, into_community, member_of, url
from tests.community_support import make_crew as build_crew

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


def make_crew(a, b, name="Friends"):
    return build_crew(P(a), P(b), name)


# --- Crews ---


def test_anybody_can_start_a_named_crew_and_becomes_its_admin(alpha, client):
    person(alpha, client, "0788111111", "grace")

    crew = social.create_crew(P("grace"), "  Early   birds ")

    assert crew.name == "Early birds" and crew.admin == P("grace")
    assert social.is_in(crew, P("grace"))
    assert [c.pk for c in social.crews_of(P("grace"))] == [crew.pk]


def test_a_crew_needs_a_clean_name(alpha, client):
    person(alpha, client, "0788111111", "grace")

    for bad in ("", "   ", "x" * 41, "big_fucker"):
        with pytest.raises(InvalidDetails):
            social.create_crew(P("grace"), bad)


def test_a_stranger_gets_an_invitation_and_a_friend_is_added_straight_in(alpha, client):
    for n, name in enumerate(("grace", "peter", "mary")):
        person(alpha, client, f"078811111{n}", name)
    first = social.create_crew(P("grace"), "Early birds")

    assert social.invite(P("grace"), first, P("peter")) == "invited"
    assert not social.is_in(first, P("peter"))
    assert Notification.objects.filter(recipient=P("peter"), kind="crew_request").exists()
    social.accept_invite(P("peter"), first)
    assert social.is_in(first, P("peter"))

    # Grace and Peter now share a crew, so Peter can add Grace to another one directly.
    second = social.create_crew(P("peter"), "Lunch crew")
    assert social.invite(P("peter"), second, P("grace")) == "added"
    assert social.is_in(second, P("grace"))
    assert Notification.objects.filter(recipient=P("grace"), kind="crew_added").exists()
    # Mary shares nothing with Peter, so she is only invited.
    assert social.invite(P("peter"), second, P("mary")) == "invited"


def test_ignoring_an_invitation_is_silent(alpha, client):
    person(alpha, client, "0788111111", "grace")
    person(alpha, client, "0788111112", "peter")
    crew = social.create_crew(P("grace"), "Early birds")
    social.invite(P("grace"), crew, P("peter"))
    before = Notification.objects.filter(recipient=P("grace")).count()

    social.decline_invite(P("peter"), crew)

    assert not social.invites_for(P("peter"))
    assert Notification.objects.filter(recipient=P("grace")).count() == before
    with pytest.raises(InvalidDetails):
        social.accept_invite(P("peter"), crew)


def test_an_invitation_lapses_after_seven_days(alpha, client):
    person(alpha, client, "0788111111", "grace")
    person(alpha, client, "0788111112", "peter")
    crew = social.create_crew(P("grace"), "Early birds")
    social.invite(P("grace"), crew, P("peter"))
    CrewInvite.objects.update(created_at=timezone.now() - timedelta(days=8))

    assert not social.invites_for(P("peter"))
    with pytest.raises(InvalidDetails):
        social.accept_invite(P("peter"), crew)
    assert social.forget_old_invites() == 1
    assert not CrewInvite.objects.exists()


def test_nobody_is_in_more_than_five_crews(alpha, client):
    person(alpha, client, "0788111111", "grace")
    for n in range(5):
        social.create_crew(P("grace"), f"Crew {n}")

    with pytest.raises(InvalidDetails):
        social.create_crew(P("grace"), "One too many")

    person(alpha, client, "0788111112", "peter")
    sixth = social.create_crew(P("peter"), "Peter's")
    with pytest.raises(InvalidDetails):
        social.invite(P("peter"), sixth, P("grace")) and social.accept_invite(P("grace"), sixth)


def test_a_crew_holds_at_most_21_people(alpha, client):
    person(alpha, client, "0788111111", "grace")
    crew = social.create_crew(P("grace"), "Everybody")
    for n in range(20):
        person(alpha, client, f"07882{n:05d}", f"friend{n:02d}")
        social.invite(P("grace"), crew, P(f"friend{n:02d}"))
        social.accept_invite(P(f"friend{n:02d}"), crew)
    person(alpha, client, "0788999999", "latecomer")

    assert social.crew_places(crew) == 21
    with pytest.raises(InvalidDetails):
        social.invite(P("grace"), crew, P("latecomer"))


def test_only_a_member_can_invite_and_only_the_admin_can_remove(alpha, client):
    for n, name in enumerate(("grace", "peter", "mary")):
        person(alpha, client, f"078811111{n}", name)
    crew = make_crew("grace", "peter")

    with pytest.raises(PermissionDenied):
        social.invite(P("mary"), crew, P("grace"))
    with pytest.raises(PermissionDenied):
        social.remove(P("peter"), crew, P("grace"))
    social.remove(P("grace"), crew, P("peter"))

    assert not social.is_in(crew, P("peter"))


def test_leaving_is_quiet_and_the_admin_role_passes_on(alpha, client):
    for n, name in enumerate(("grace", "peter", "mary")):
        person(alpha, client, f"078811111{n}", name)
    crew = make_crew("grace", "peter")
    social.invite(P("grace"), crew, P("mary"))
    social.accept_invite(P("mary"), crew)
    lines_before = crew.chat.count()

    social.leave(P("grace"), crew)
    crew.refresh_from_db()

    assert crew.admin == P("peter")  # the person who has been in longest
    assert crew.chat.count() == lines_before  # no "grace left" line
    social.leave(P("peter"), crew)
    social.leave(P("mary"), crew)
    assert not Crew.objects.filter(pk=crew.pk).exists()  # an empty crew ends


def test_the_group_chat_is_for_members_and_muting_stops_the_notices(alpha, client):
    for n, name in enumerate(("grace", "peter", "mary")):
        person(alpha, client, f"078811111{n}", name)
    crew = make_crew("grace", "peter")
    social.invite(P("grace"), crew, P("mary"))
    social.accept_invite(P("mary"), crew)
    social.set_muted(P("mary"), crew, True)

    social.say(P("grace"), crew, "Training at 6")

    assert Notification.objects.filter(recipient=P("peter"), kind="crew_message").count() == 1
    assert not Notification.objects.filter(recipient=P("mary"), kind="crew_message").exists()
    # A busy chat does not pile up notices.
    social.say(P("grace"), crew, "Bring water")
    assert Notification.objects.filter(recipient=P("peter"), kind="crew_message").count() == 1
    assert [m.text for m in social.chat(P("peter"), crew)] == ["Training at 6", "Bring water"]
    outsider = person(alpha, client, "0788111119", "outsider")
    assert outsider  # a member of the gym, but not of the crew
    with pytest.raises(PermissionDenied):
        social.say(P("outsider"), crew, "hi")
    with pytest.raises(PermissionDenied):
        social.chat(P("outsider"), crew)


def test_a_crew_message_must_be_clean_and_short(alpha, client):
    person(alpha, client, "0788111111", "grace")
    crew = social.create_crew(P("grace"), "Early birds")

    for bad in ("", "x" * 1001, "big_fucker"):
        with pytest.raises(InvalidDetails):
            social.say(P("grace"), crew, bad)


def test_the_following_feed_includes_my_crews(alpha, client):
    grace = person(alpha, client, "0788111111", "grace")
    person(alpha, client, "0788111112", "peter")
    make_crew("grace", "peter")
    posts.create_post(P("peter"), kind="tip", topic="training", text="Crew tip")

    page = client.get(url("home", grace) + "?feed=following").content.decode()

    assert "Crew tip" in page


def test_crew_pages_work_from_the_card(alpha, client):
    grace = person(alpha, client, "0788111111", "grace")
    peter = person(alpha, client, "0788111112", "peter")

    made = client.post(url("crew", grace), {"name": "Early birds"})
    crew = Crew.objects.get()
    assert made.status_code == 302 and made["Location"] == url("crew_detail", grace, crew.public_id)

    client.post(url("crew_invite", grace, crew.public_id), {"username": "@Peter"})
    other = client.__class__()
    assert "Early birds" in other.get(url("crew", peter)).content.decode()
    other.post(url("crew_answer", peter, crew.public_id), {"answer": "accept"})
    other.post(url("crew_detail", peter, crew.public_id), {"text": "Hello crew"})

    page = client.get(url("crew_detail", grace, crew.public_id)).content.decode()
    assert "Hello crew" in page and "@peter" in page and "Remove" in page
    assert "Hello crew" in other.get(url("crew_detail", peter, crew.public_id)).content.decode()
    assert "Remove" not in other.get(url("crew_detail", peter, crew.public_id)).content.decode()
    assert client.get(url("crew_activity", grace, crew.public_id)).status_code == 200


def test_somebody_outside_a_crew_cannot_open_it(alpha, client):
    grace = person(alpha, client, "0788111111", "grace")
    peter = person(alpha, client, "0788111112", "peter")
    crew = social.create_crew(P("grace"), "Private crew")

    other = client.__class__()
    assert other.get(url("crew_detail", peter, crew.public_id)).status_code == 404
    assert other.get(url("crew_activity", peter, crew.public_id)).status_code == 404
    assert other.post(url("crew_leave", peter, crew.public_id)).status_code == 404
    assert grace


def test_somebodys_page_offers_to_add_them_to_one_of_my_crews(alpha, client):
    grace = person(alpha, client, "0788111111", "grace")
    person(alpha, client, "0788111112", "peter")
    crew = social.create_crew(P("grace"), "Early birds")

    page = client.get(url("person", grace, "peter")).content.decode()
    assert "Early birds" in page and "Add to a crew" in page

    client.post(url("crew_ask", grace, "peter"), {"crew": str(crew.public_id)})
    assert CrewInvite.objects.filter(crew=crew, to_profile=P("peter")).exists()
    client.post(url("crew_ask", grace, "peter"), {"crew": "not-a-crew"})  # does not crash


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
        social.create_crew(P("teen_t"), "Teens")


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


def test_leaving_a_crew_keeps_the_one_to_one_messages(alpha, client):
    person(alpha, client, "0788111111", "grace")
    person(alpha, client, "0788111112", "peter")
    crew = make_crew("grace", "peter")
    social.send_message(P("grace"), P("peter"), "hello")

    social.leave(P("grace"), crew)

    assert Message.objects.count() == 1
    # Strangers again: the next message would go as a request.
    assert social.can_send(P("grace"), P("peter")) == "request"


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
    social.send_message(P("peter"), P("grace"), "Hello")

    other_client = client.__class__()
    mine = client.get(url("notifications", grace)).content.decode()
    theirs = other_client.get(url("notifications", peter)).content.decode()

    assert "@peter sent you a message request." in mine
    assert "sent you a message request" not in theirs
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
