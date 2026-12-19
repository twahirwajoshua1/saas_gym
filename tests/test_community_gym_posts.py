"""The gym itself can post in the community, through its owner or staff the owner allowed."""

import pytest
from django.core.exceptions import PermissionDenied
from django.test import Client
from django.urls import reverse

from apps.audit.models import AuditEntry
from apps.community import posts, social
from apps.community import services as community
from apps.community.models import Post, Profile, ProfileKind
from apps.gyms.models import Role
from apps.members.services import InvalidDetails
from apps.team import services as team
from tests.community_support import community_gym, into_community, member_of, url

pytestmark = pytest.mark.django_db


@pytest.fixture
def alpha(make_gym):
    return community_gym(make_gym)


@pytest.fixture
def bravo(make_gym):
    return community_gym(make_gym, "Bravo Fitness", "0788000002")


def signed_in(staff):
    """A browser of its own, so it does not share cookies with the member's."""
    browser = Client()
    browser.force_login(staff.user)
    browser.get(reverse("gyms:enter"))
    return browser


def share(browser, text="Drink water before training", **extra):
    return browser.post(
        reverse("community:s_post_new"),
        {"kind": "tip", "topic": "nutrition", "text": text, **extra},
    )


def test_the_owner_posts_as_the_gym_and_the_log_says_who(alpha):
    browser = signed_in(alpha)

    response = share(browser)

    assert response.status_code == 302
    post = Post.objects.get()
    assert post.author.kind == ProfileKind.GYM and post.author.gym == alpha.gym
    assert post.author.username == "alpha_fitness"
    entry = AuditEntry.objects.get(action="community.gym_post")
    assert entry.gym == alpha.gym and entry.actor == alpha.assignment.person


def test_a_receptionist_cannot_post_for_the_gym_until_the_owner_allows_it(alpha, add_staff):
    desk = add_staff(alpha.gym, "0788000005", Role.RECEPTIONIST, "Desk Dora")
    browser = signed_in(desk)

    assert browser.get(reverse("community:s_home")).status_code == 403
    assert share(browser).status_code == 403
    assert not Post.objects.exists()

    team.set_can_post_for_gym(by=alpha.assignment, assignment=desk.assignment, allowed=True)
    desk.assignment.refresh_from_db()

    assert share(signed_in(desk)).status_code == 302
    assert Post.objects.get().author.is_gym
    entry = AuditEntry.objects.get(action="community.gym_post")
    assert entry.actor == desk.assignment.person


def test_taking_the_tick_away_stops_it_at_once(alpha, add_staff):
    desk = add_staff(alpha.gym, "0788000005", Role.RECEPTIONIST, "Desk Dora")
    team.set_can_post_for_gym(by=alpha.assignment, assignment=desk.assignment, allowed=True)
    browser = signed_in(desk)
    assert share(browser).status_code == 302

    team.set_can_post_for_gym(by=alpha.assignment, assignment=desk.assignment, allowed=False)

    assert share(browser, "Another one").status_code == 403
    assert Post.objects.count() == 1


def test_only_the_owner_gives_the_tick_and_only_for_their_own_gym(alpha, bravo, add_staff):
    desk = add_staff(alpha.gym, "0788000005", Role.RECEPTIONIST, "Desk Dora")
    with pytest.raises(PermissionDenied):
        team.set_can_post_for_gym(by=desk.assignment, assignment=desk.assignment, allowed=True)
    with pytest.raises(PermissionDenied):
        team.set_can_post_for_gym(by=bravo.assignment, assignment=desk.assignment, allowed=True)

    desk.assignment.refresh_from_db()
    assert desk.assignment.can_post_for_gym is False


def test_a_coach_with_the_tick_may_choose_to_post_as_the_gym(alpha, add_staff):
    coach = add_staff(alpha.gym, "0788000070", Role.TRAINER, "Eric Habimana")
    browser = signed_in(coach)
    browser.post(reverse("community:s_welcome"), {"username": "coach_eric"})

    # Without the tick there is no choice, and asking for it anyway posts as the coach.
    page = browser.get(reverse("community:s_post_new")).content.decode()
    assert "Post as the gym" not in page
    share(browser, "From the coach", as_gym="1")
    assert Post.objects.get().author.is_trainer

    team.set_can_post_for_gym(by=alpha.assignment, assignment=coach.assignment, allowed=True)
    page = signed_in(coach).get(reverse("community:s_post_new")).content.decode()
    assert "Post as the gym" in page
    share(signed_in(coach), "From the gym", as_gym="1")
    share(signed_in(coach), "From the coach again")

    kinds = {p.text: p.author.kind for p in Post.objects.all()}
    assert kinds["From the gym"] == ProfileKind.GYM
    assert kinds["From the coach again"] == ProfileKind.TRAINER


def test_the_gym_posts_tips_and_tutorials_but_not_personal_records(alpha):
    browser = signed_in(alpha)

    share(browser, kind="record")

    assert not Post.objects.exists()


def test_the_gym_has_no_crew_messages_or_challenges(alpha, client):
    member = member_of(alpha, "0788111111")
    into_community(client, member, "grace")
    gym = community.gym_profile(alpha.gym)
    grace = Profile.objects.get(username="grace")

    with pytest.raises(PermissionDenied):
        social.send_message(gym, grace, "hello")
    with pytest.raises(PermissionDenied):
        social.create_crew(gym, "Gym crew")
    assert not community.can_take_part(gym) and community.can_post(gym)


def test_members_can_follow_the_gym_and_see_its_posts(alpha, client):
    member = member_of(alpha, "0788111111")
    into_community(client, member, "grace")
    share(signed_in(alpha), "Gym news")
    gym = Profile.objects.get(kind=ProfileKind.GYM)

    client.post(url("follow", member, gym.username), {"on": "1"})
    page = client.get(url("home", member) + "?feed=following").content.decode()

    assert "Gym news" in page and "Gym" in page


def test_each_gym_has_its_own_profile_and_it_is_made_once(alpha, bravo):
    first = community.gym_profile(alpha.gym)
    again = community.gym_profile(alpha.gym)
    other = community.gym_profile(bravo.gym)

    assert first.pk == again.pk and first.pk != other.pk
    assert Profile.objects.filter(kind=ProfileKind.GYM).count() == 2
    assert other.username == "bravo_fitness"


def test_the_gym_cannot_post_while_it_is_stopped_by_us(alpha):
    gym = community.gym_profile(alpha.gym)
    gym.posting_blocked = True
    gym.save(update_fields=["posting_blocked"])

    with pytest.raises(PermissionDenied):
        posts.create_gym_post(by=alpha.assignment, kind="tip", topic="training", text="Hi")


def test_a_gym_post_still_needs_words(alpha):
    with pytest.raises(InvalidDetails):
        posts.create_gym_post(by=alpha.assignment, kind="tip", topic="training", text="")


def test_the_owner_ticks_a_staff_member_on_the_staff_page(alpha, add_staff):
    desk = add_staff(alpha.gym, "0788000005", Role.RECEPTIONIST, "Desk Dora")
    browser = signed_in(alpha)
    edit = reverse("team:staff_edit", args=[desk.assignment.person.public_id])

    assert "May post for the gym" in browser.get(edit).content.decode()
    browser.post(edit, {"role": Role.RECEPTIONIST, "can_post_for_gym": "on"})

    desk.assignment.refresh_from_db()
    assert desk.assignment.can_post_for_gym is True
