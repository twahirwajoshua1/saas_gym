"""Who is emailed when a community report arrives: set in the admin pages, not in code."""

from unittest import mock

import pytest
from django.core import mail
from django.core.exceptions import PermissionDenied
from django.test import override_settings
from django.urls import reverse

from apps.accounts import services as accounts
from apps.accounts.models import AlertAddress
from apps.audit.models import AuditEntry
from apps.community import moderation, posts
from apps.community.models import Profile
from apps.members.services import InvalidDetails
from tests.community_support import community_gym, into_community, member_of
from tests.conftest import TEST_PASSWORD

pytestmark = pytest.mark.django_db

MAILBOX = {"EMAIL_HOST": "smtp.example.test", "DEFAULT_FROM_EMAIL": "system@example.test"}


@pytest.fixture
def admin_user():
    return accounts.create_platform_admin(
        full_name="Platform Owner", phone="0788999999", password=TEST_PASSWORD
    )


@pytest.fixture
def alpha(make_gym):
    return community_gym(make_gym)


def file_a_report(alpha, client):
    for n, name in enumerate(("grace", "peter")):
        into_community(client, member_of(alpha, f"078811111{n}", name.title()), name)
    post = posts.create_post(
        Profile.objects.get(username="grace"), kind="tip", topic="training", text="A tip"
    )
    return moderation.report(Profile.objects.get(username="peter"), post=post, reason="offensive")


def test_staff_add_and_remove_addresses_and_it_is_logged(admin_user):
    made = moderation.add_alert_address(admin_user, "  Owner@Example.test ")

    assert made.email == "owner@example.test"
    assert AuditEntry.objects.filter(
        action="community.alert_address_added", gym__isnull=True
    ).exists()

    moderation.remove_alert_address(admin_user, made.pk)

    assert not AlertAddress.objects.exists()
    assert AuditEntry.objects.filter(action="community.alert_address_removed").exists()


def test_a_bad_duplicate_or_eleventh_address_is_refused(admin_user):
    moderation.add_alert_address(admin_user, "one@example.test")

    for bad in ("not an email", "", "one@example.test"):
        with pytest.raises(InvalidDetails):
            moderation.add_alert_address(admin_user, bad)
    for n in range(9):
        moderation.add_alert_address(admin_user, f"p{n}@example.test")
    with pytest.raises(InvalidDetails):
        moderation.add_alert_address(admin_user, "eleven@example.test")


def test_only_platform_staff_manage_the_list(alpha, client):
    with pytest.raises(PermissionDenied):
        moderation.add_alert_address(alpha.user, "x@example.test")
    client.force_login(alpha.user)
    assert client.get(reverse("platformadmin:alert_emails")).status_code == 403


@override_settings(**MAILBOX)
def test_a_report_emails_everybody_on_the_list_without_saying_what_it_was(
    alpha, admin_user, client, django_capture_on_commit_callbacks
):
    moderation.add_alert_address(admin_user, "owner@example.test")
    moderation.add_alert_address(admin_user, "backup@example.test")

    with django_capture_on_commit_callbacks(execute=True):
        file_a_report(alpha, client)

    assert len(mail.outbox) == 1
    sent = mail.outbox[0]
    assert sorted(sent.to) == ["backup@example.test", "owner@example.test"]
    assert "grace" not in sent.body and "peter" not in sent.body and "A tip" not in sent.body


@override_settings(EMAIL_HOST="", DEFAULT_FROM_EMAIL="")
def test_nothing_is_sent_while_no_mailbox_is_set_up(
    alpha, admin_user, client, django_capture_on_commit_callbacks
):
    moderation.add_alert_address(admin_user, "owner@example.test")

    with django_capture_on_commit_callbacks(execute=True):
        file_a_report(alpha, client)

    assert mail.outbox == []
    client.force_login(admin_user)
    page = client.get(reverse("platformadmin:alert_emails")).content.decode()
    assert "not set up on this server" in page


@override_settings(**MAILBOX)
def test_nothing_is_sent_with_nobody_on_the_list(alpha, client, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        file_a_report(alpha, client)

    assert mail.outbox == []


@override_settings(**MAILBOX)
def test_a_mail_failure_never_stops_the_report(
    alpha, admin_user, client, django_capture_on_commit_callbacks
):
    moderation.add_alert_address(admin_user, "owner@example.test")

    with mock.patch("apps.community.moderation.send_mail", side_effect=OSError("down")):
        with django_capture_on_commit_callbacks(execute=True):
            made = file_a_report(alpha, client)

    assert made.pk is not None and not mail.outbox


@override_settings(**MAILBOX)
def test_the_admin_page_adds_and_removes(admin_user, client):
    client.force_login(admin_user)
    page = reverse("platformadmin:alert_emails")

    client.post(page, {"email": "owner@example.test"})
    assert "owner@example.test" in client.get(page).content.decode()
    shown = client.post(page, {"email": "owner@example.test"}).content.decode()
    assert "already on the list" in shown

    client.post(page, {"remove": str(AlertAddress.objects.get().pk)})
    assert not AlertAddress.objects.exists()
