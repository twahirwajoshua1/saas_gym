"""Community, stage 6: the service worker, phone subscriptions and push messages."""

import json
from unittest import mock

import pytest
from django.urls import reverse

from apps.community import push, social
from apps.community.models import Notification, Profile, PushSubscription
from tests.community_support import (
    community_gym,
    into_community,
    invite_to_new_crew,
    make_crew,
    member_of,
    url,
)

pytestmark = pytest.mark.django_db

KEYS = {
    "VAPID_PUBLIC_KEY": "BPublicKeyForTests",
    "VAPID_PRIVATE_KEY": "privateKeyForTests",
    "VAPID_SUBJECT": "mailto:test@example.com",
}


@pytest.fixture
def alpha(make_gym):
    return community_gym(make_gym)


@pytest.fixture
def push_on(settings):
    for name, value in KEYS.items():
        setattr(settings, name, value)


@pytest.fixture
def push_off(settings):
    settings.VAPID_PUBLIC_KEY = settings.VAPID_PRIVATE_KEY = settings.VAPID_SUBJECT = ""


def P(name) -> Profile:
    return Profile.objects.get(username=name)


def person(staff, client, phone, username):
    member = member_of(staff, phone, username.title())
    into_community(client, member, username)
    return member


SUB = {"endpoint": "https://push.example.com/abc", "keys": {"p256dh": "pk", "auth": "ak"}}


def subscribe(client, member, data=None):
    return client.post(
        url("push_subscribe", member), json.dumps(data or SUB), content_type="application/json"
    )


def test_the_service_worker_is_served_from_the_top_with_the_right_headers(client):
    response = client.get("/sw.js")

    assert response.status_code == 200
    assert response["Service-Worker-Allowed"] == "/"
    assert response["Content-Type"].startswith("text/javascript")
    assert "no-cache" in response["Cache-Control"]
    body = response.content.decode()
    assert 'addEventListener("push"' in body and "setAppBadge" in body and "CARD" in body


def test_the_member_card_manifest_is_standalone_with_icons(alpha, client):
    member = member_of(alpha, "0788111111")
    data = client.get(reverse("memberapp:manifest", args=[member.card_token])).json()

    assert data["display"] == "standalone" and len(data["icons"]) >= 2


def test_the_button_is_hidden_when_push_is_not_set_up(alpha, client, push_off):
    grace = person(alpha, client, "0788111111", "grace")

    page = client.get(url("notifications", grace)).content.decode()

    assert "Turn on notifications" not in page
    assert subscribe(client, grace).status_code == 400  # and it refuses to pretend


def test_the_button_shows_when_push_is_set_up(alpha, client, push_on):
    grace = person(alpha, client, "0788111111", "grace")

    page = client.get(url("notifications", grace)).content.decode()

    assert "Turn on notifications" in page and KEYS["VAPID_PUBLIC_KEY"] in page


def test_subscribe_and_unsubscribe(alpha, client, push_on):
    grace = person(alpha, client, "0788111111", "grace")

    assert subscribe(client, grace).status_code == 204
    assert PushSubscription.objects.filter(profile=P("grace")).count() == 1
    subscribe(client, grace)  # the same phone again changes nothing
    assert PushSubscription.objects.count() == 1

    client.post(
        url("push_unsubscribe", grace),
        json.dumps({"endpoint": SUB["endpoint"]}),
        content_type="application/json",
    )
    assert PushSubscription.objects.count() == 0


def test_a_bad_subscription_is_refused(alpha, client, push_on):
    grace = person(alpha, client, "0788111111", "grace")
    assert (
        subscribe(client, grace, {"endpoint": "http://not-secure", "keys": {}}).status_code == 400
    )
    assert subscribe(client, grace, {"nothing": 1}).status_code == 400


def test_no_push_is_attempted_without_keys(alpha, client, push_off):
    person(alpha, client, "0788111111", "grace")
    PushSubscription.objects.create(
        profile=P("grace"), endpoint="https://x.example/1", p256dh="a", auth="b"
    )
    note = Notification.objects.create(recipient=P("grace"), kind="message", text="x")

    with mock.patch("pywebpush.webpush") as sender:
        assert push.send_for(note) == 0

    sender.assert_not_called()


def test_a_push_carries_no_name_no_message_and_no_phone(
    alpha, client, push_on, django_capture_on_commit_callbacks
):
    person(alpha, client, "0788111111", "grace")
    person(alpha, client, "0788111112", "peter")
    PushSubscription.objects.create(
        profile=P("grace"), endpoint="https://x.example/1", p256dh="a", auth="b", open_url="/home/"
    )
    make_crew(P("peter"), P("grace"))

    with mock.patch("pywebpush.webpush") as sender:
        with django_capture_on_commit_callbacks(execute=True):
            social.send_message(P("peter"), P("grace"), "Secret words 0788111112")

    assert sender.called
    sent = sender.call_args.kwargs["data"]
    assert "peter" not in sent and "Secret" not in sent and "0788" not in sent
    assert json.loads(sent)["body"] == "New message in Community"


def test_a_gone_phone_is_removed_after_a_410(alpha, client, push_on):
    from pywebpush import WebPushException

    person(alpha, client, "0788111111", "grace")
    PushSubscription.objects.create(
        profile=P("grace"), endpoint="https://x.example/1", p256dh="a", auth="b"
    )
    note = Notification.objects.create(recipient=P("grace"), kind="message", text="x")
    gone = mock.Mock(status_code=410)

    with mock.patch("pywebpush.webpush", side_effect=WebPushException("gone", response=gone)):
        push.send_for(note)

    assert PushSubscription.objects.count() == 0


def test_a_failing_push_never_stops_the_action(
    alpha, client, push_on, django_capture_on_commit_callbacks
):
    person(alpha, client, "0788111111", "grace")
    person(alpha, client, "0788111112", "peter")
    PushSubscription.objects.create(
        profile=P("grace"), endpoint="https://x.example/1", p256dh="a", auth="b"
    )

    with mock.patch("pywebpush.webpush", side_effect=RuntimeError("network down")):
        with django_capture_on_commit_callbacks(execute=True):
            invite_to_new_crew(P("peter"), P("grace"))

    assert Notification.objects.filter(recipient=P("grace"), kind="crew_request").exists()
    assert PushSubscription.objects.count() == 1  # a temporary failure keeps the phone


def test_other_failures_keep_the_phone_subscribed(alpha, client, push_on):
    from pywebpush import WebPushException

    person(alpha, client, "0788111111", "grace")
    PushSubscription.objects.create(
        profile=P("grace"), endpoint="https://x.example/1", p256dh="a", auth="b"
    )
    note = Notification.objects.create(recipient=P("grace"), kind="message", text="x")
    busy = mock.Mock(status_code=503)

    with mock.patch("pywebpush.webpush", side_effect=WebPushException("busy", response=busy)):
        assert push.send_for(note) == 0

    assert PushSubscription.objects.count() == 1


def test_the_install_guide_opens(alpha, client):
    grace = person(alpha, client, "0788111111", "grace")

    page = client.get(url("install", grace)).content.decode()

    assert "Add to Home Screen" in page and "Install app" in page


def test_the_badge_count_is_on_the_page(alpha, client):
    grace = person(alpha, client, "0788111111", "grace")
    person(alpha, client, "0788111112", "peter")
    invite_to_new_crew(P("peter"), P("grace"))

    page = client.get(url("home", grace)).content.decode()

    assert 'data-unread="1"' in page


def test_the_key_command_prints_three_lines_and_writes_nothing(capsys):
    from django.core.management import call_command

    call_command("make_push_keys")

    out = capsys.readouterr().out
    assert "VAPID_PUBLIC_KEY=" in out and "VAPID_PRIVATE_KEY=" in out and "VAPID_SUBJECT=" in out
