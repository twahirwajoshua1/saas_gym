"""Community, stage 5: blocked words, reports, automatic hiding, platform actions."""

import pytest
from django.core.exceptions import PermissionDenied
from django.urls import reverse

from apps.accounts import services as accounts
from apps.audit.models import AuditEntry
from apps.community import challenges, moderation, posts, social
from apps.community import services as community
from apps.community.blocked_words import contains_blocked_word
from apps.community.models import (
    CrewMember,
    Like,
    Message,
    Post,
    Profile,
    Report,
    ReportOutcome,
)
from apps.members.services import InvalidDetails
from tests.community_support import community_gym, into_community, make_crew, member_of, url
from tests.conftest import TEST_PASSWORD

pytestmark = pytest.mark.django_db


@pytest.fixture
def alpha(make_gym):
    return community_gym(make_gym)


@pytest.fixture
def admin_user():
    return accounts.create_platform_admin(
        full_name="Platform Owner", phone="0788999999", password=TEST_PASSWORD
    )


def P(name) -> Profile:
    return Profile.objects.get(username=name)


def person(staff, client, phone, username):
    member = member_of(staff, phone, username.title())
    into_community(client, member, username)
    return member


def tip(name, text="Stretch well") -> Post:
    return posts.create_post(P(name), kind="tip", topic="training", text=text)


# --- Blocked words ---


@pytest.mark.parametrize(
    ("text", "blocked"),
    [
        ("what the FUCK", True),
        ("Shit happens", True),
        ("big_dick_fan", True),
        ("The class was great", False),  # a short word inside a longer word is fine
        ("Scunthorpe", False),
        ("assistant coach", False),
        ("", False),
    ],
)
def test_the_blocked_word_check_matches_whole_words_in_any_case(text, blocked):
    assert contains_blocked_word(text) is blocked


def test_a_blocked_word_is_refused_in_every_text_field(alpha, client):
    person(alpha, client, "0788111111", "grace")
    person(alpha, client, "0788111112", "peter")
    make_crew(P("grace"), P("peter"))

    with pytest.raises(InvalidDetails):
        tip("grace", "you are a bitch")
    with pytest.raises(InvalidDetails):
        community.set_about(P("grace"), "I like shit")
    with pytest.raises(InvalidDetails):
        community.clean_username("big_fucker")
    with pytest.raises(InvalidDetails):
        social.send_message(P("grace"), P("peter"), "what a whore")
    with pytest.raises(InvalidDetails):
        challenges.create_challenge(P("grace"), topic="training", text="fuck pushups", unit="reps")


# --- Reporting ---


def test_one_report_per_person_per_target(alpha, client):
    person(alpha, client, "0788111111", "grace")
    person(alpha, client, "0788111112", "peter")
    post = tip("grace")

    moderation.report(P("peter"), post=post, reason="spam")
    with pytest.raises(InvalidDetails):
        moderation.report(P("peter"), post=post, reason="offensive")

    assert Report.objects.count() == 1


def test_you_cannot_report_your_own_post_or_yourself(alpha, client):
    person(alpha, client, "0788111111", "grace")
    post = tip("grace")
    with pytest.raises(InvalidDetails):
        moderation.report(P("grace"), post=post, reason="spam")
    with pytest.raises(InvalidDetails):
        moderation.report(P("grace"), profile=P("grace"), reason="spam")


def test_a_report_needs_a_valid_reason(alpha, client):
    person(alpha, client, "0788111111", "grace")
    person(alpha, client, "0788111112", "peter")
    with pytest.raises(InvalidDetails):
        moderation.report(P("peter"), post=tip("grace"), reason="because")


def test_the_third_different_reporter_hides_a_post_and_the_second_does_not(alpha, client):
    person(alpha, client, "0788111111", "grace")
    for n, name in enumerate(("amy", "ben", "cora")):
        person(alpha, client, f"078822222{n}", name)
    post = tip("grace")

    moderation.report(P("amy"), post=post, reason="spam")
    moderation.report(P("ben"), post=post, reason="spam")
    post.refresh_from_db()
    assert post.hidden_at is None

    moderation.report(P("cora"), post=post, reason="spam")
    post.refresh_from_db()
    assert post.hidden_at is not None and post.hidden_reason == "reports"
    assert not posts.visible_posts().filter(pk=post.pk).exists()


def test_only_the_recipient_can_report_a_message(alpha, client):
    person(alpha, client, "0788111111", "grace")
    person(alpha, client, "0788111112", "peter")
    person(alpha, client, "0788111113", "other")
    social.send_message(P("grace"), P("peter"), "hello")
    message = Message.objects.get()

    with pytest.raises(PermissionDenied):
        moderation.report(P("other"), message=message, reason="spam")
    made = moderation.report(P("peter"), message=message, reason="offensive")

    assert made.message_text == "hello"


def test_the_report_pages_in_the_community_work(alpha, client):
    grace = person(alpha, client, "0788111111", "grace")
    person(alpha, client, "0788111112", "peter")
    post = tip("peter")

    page = client.get(url("report_new", grace, "post", post.public_id))
    assert page.status_code == 200 and "Only our team reads reports" in page.content.decode()
    client.post(url("report_new", grace, "post", post.public_id), {"reason": "spam"})

    assert Report.objects.filter(reporter=P("grace"), post=post).exists()


# --- The platform team ---


def test_only_platform_staff_reach_the_reports_page(alpha, admin_user, client):
    person(alpha, client, "0788111111", "grace")
    assert client.get(reverse("platformadmin:report_list")).status_code in (302, 403)

    client.force_login(alpha.user)  # a gym owner is not platform staff
    assert client.get(reverse("platformadmin:report_list")).status_code == 403

    client.force_login(admin_user)
    assert client.get(reverse("platformadmin:report_list")).status_code == 200


def make_report(alpha, client, reason="offensive"):
    person(alpha, client, "0788111111", "grace")
    person(alpha, client, "0788111112", "peter")
    post = tip("grace", "Something questionable")
    return post, moderation.report(P("peter"), post=post, reason=reason)


def test_the_menu_shows_how_many_reports_are_waiting(alpha, admin_user, client):
    make_report(alpha, client)
    client.force_login(admin_user)

    page = client.get(reverse("platformadmin:gym_list")).content.decode()

    # The count sits in a small badge (decision 0054).
    assert 'Reports<span class="count">1</span>' in page
    assert moderation.open_count(admin_user) == 1


def act(client, report, action):
    return client.post(reverse("platformadmin:report_act", args=[report.pk]), {"action": action})


def test_staff_can_dismiss_and_it_is_audited_without_a_gym(alpha, admin_user, client):
    post, report = make_report(alpha, client)
    client.force_login(admin_user)

    act(client, report, "dismiss")

    report.refresh_from_db()
    assert report.outcome == ReportOutcome.DISMISSED and report.resolved_at is not None
    entry = AuditEntry.objects.get(action="community.report_dismissed")
    assert entry.gym_id is None


def test_staff_can_hide_and_restore_a_post_and_the_author_is_told(alpha, admin_user, client):
    post, report = make_report(alpha, client)
    client.force_login(admin_user)

    act(client, report, "hide")
    post.refresh_from_db()
    assert post.hidden_at is not None and post.hidden_reason == "staff"
    assert AuditEntry.objects.filter(action="community.post_hidden", gym__isnull=True).exists()
    assert P("grace").notifications.filter(kind="moderation").count() == 1

    act(client, report, "restore")
    post.refresh_from_db()
    assert post.hidden_at is None
    assert AuditEntry.objects.filter(action="community.post_restored").exists()


def test_staff_can_stop_a_person_posting(alpha, admin_user, client):
    post, report = make_report(alpha, client)
    client.force_login(admin_user)

    act(client, report, "stop")

    assert P("grace").posting_blocked
    with pytest.raises(PermissionDenied):
        tip("grace", "again")
    assert AuditEntry.objects.filter(action="community.posting_stopped").exists()


def test_removing_a_person_wipes_what_they_made_everywhere(alpha, admin_user, client):
    post, report = make_report(alpha, client)
    make_crew(P("grace"), P("peter"))
    social.send_message(P("grace"), P("peter"), "private words")
    Like.objects.create(profile=P("grace"), post=tip("peter", "Peter tip"))
    client.force_login(admin_user)

    act(client, report, "remove")

    grace = P("grace")
    post.refresh_from_db()
    assert grace.removed_at is not None
    assert post.deleted_at is not None and post.text == ""
    assert not Message.objects.exists()
    assert not CrewMember.objects.filter(profile=grace).exists()
    assert not Like.objects.filter(profile=grace).exists()
    assert AuditEntry.objects.filter(action="community.person_removed", gym__isnull=True).exists()


def test_a_removed_person_cannot_enter_again(alpha, admin_user, client):
    member = member_of(alpha, "0788111111", "Grace K")
    into_community(client, member, "grace")
    person(alpha, client, "0788111112", "peter")
    report = moderation.report(P("peter"), profile=P("grace"), reason="offensive")
    moderation.remove_person(admin_user, report)

    page = client.get(url("home", member))

    assert page.status_code in (403, 404)
    assert "Welcome" not in page.content.decode()


def test_staff_actions_need_platform_staff(alpha, client):
    post, report = make_report(alpha, client)
    with pytest.raises(PermissionDenied):
        moderation.dismiss(alpha.user, report)
