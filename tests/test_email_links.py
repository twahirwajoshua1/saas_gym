"""
Optional email, confirmed by a link; a lost card link sent by email; a staff
password reset by email; the profile ring (decision 0053).
"""

import re

import pytest
from django.core import mail
from django.core.cache import cache
from django.urls import reverse

from apps.accounts.models import User
from apps.people import email as people_email
from tests.community_support import community_gym, member_of

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def mailbox(settings):
    settings.EMAIL_HOST = "smtp.example.org"
    settings.DEFAULT_FROM_EMAIL = "gymos@example.org"
    cache.clear()
    yield
    cache.clear()


def profile_url(member):
    return reverse("memberapp:profile", args=[member.card_token])


def link_in(message):
    return re.search(r"https?://\S+", message.body).group(0)


def save_email(client, member, address):
    return client.post(profile_url(member), {"action": "email", "email": address}, follow=True)


def test_a_member_confirms_their_email_with_the_emailed_link(make_gym, client):
    grace = member_of(community_gym(make_gym), "0788111111")

    page = save_email(client, grace, "Grace@Example.org").content.decode()

    grace.person.refresh_from_db()
    assert grace.person.email == "grace@example.org"
    assert not grace.person.email_confirmed
    assert "Not confirmed" in page
    assert len(mail.outbox) == 1
    client.get(link_in(mail.outbox[0]))
    grace.person.refresh_from_db()
    assert grace.person.email_confirmed
    assert "Confirmed" in client.get(profile_url(grace)).content.decode()


def test_changing_the_email_needs_a_new_confirmation(make_gym, client):
    grace = member_of(community_gym(make_gym), "0788111111")
    save_email(client, grace, "grace@example.org")
    old_link = link_in(mail.outbox[0])

    save_email(client, grace, "other@example.org")
    client.get(old_link)  # the link for the old address no longer confirms anything

    grace.person.refresh_from_db()
    assert grace.person.email == "other@example.org"
    assert not grace.person.email_confirmed


def test_a_broken_link_confirms_nothing(make_gym, client):
    page = client.get(reverse("memberapp:email_confirm", args=["not-a-real-code"]))
    assert "does not work" in page.content.decode()


def test_without_a_mailbox_nothing_pretends_to_be_sent(make_gym, client, settings):
    settings.EMAIL_HOST = ""
    grace = member_of(community_gym(make_gym), "0788111111")

    page = save_email(client, grace, "grace@example.org").content.decode()

    assert mail.outbox == []
    assert "cannot send emails yet" in page


def test_lost_card_link_goes_only_to_a_confirmed_email(make_gym, client):
    grace = member_of(community_gym(make_gym), "0788111111")
    find = reverse("memberapp:find_card")

    save_email(client, grace, "grace@example.org")
    mail.outbox.clear()
    unconfirmed = client.post(find, {"email": "grace@example.org"}).content.decode()
    assert mail.outbox == []

    person = grace.person
    person.refresh_from_db()
    person.confirmed_email = person.email
    person.save()
    confirmed = client.post(find, {"email": "grace@example.org"}).content.decode()

    assert len(mail.outbox) == 1
    assert grace.card_token in mail.outbox[0].body
    assert "Alpha Fitness" in mail.outbox[0].body
    assert unconfirmed == confirmed  # the page never tells who has a card


def test_the_card_link_form_cannot_flood_an_inbox(make_gym, client):
    grace = member_of(community_gym(make_gym), "0788111111")
    people_email.set_email(grace.person, "grace@example.org")
    grace.person.confirmed_email = "grace@example.org"
    grace.person.save()

    for _ in range(6):
        client.post(reverse("memberapp:find_card"), {"email": "grace@example.org"})

    assert len(mail.outbox) == 3


def test_staff_reset_their_password_with_an_emailed_link(make_gym, client):
    owner = make_gym("Alpha Fitness", "0788000001")
    User.objects.filter(pk=owner.user.pk).update(email="owner@example.org")

    client.post(reverse("accounts:forgot_password"), {"email": "OWNER@example.org"})
    assert len(mail.outbox) == 1
    link = link_in(mail.outbox[0])
    new = {"new_password": "Kigali-Sunrise-42", "new_password_again": "Kigali-Sunrise-42"}
    client.post(link, new)

    owner.user.refresh_from_db()
    assert owner.user.check_password("Kigali-Sunrise-42")
    assert "does not work" in client.get(link).content.decode()  # a link works once


def test_the_platform_team_cannot_reset_by_email(make_gym, client):
    owner = make_gym("Alpha Fitness", "0788000001")
    User.objects.filter(pk=owner.user.pk).update(email="team@example.org", is_staff=True)

    page = client.post(reverse("accounts:forgot_password"), {"email": "team@example.org"})

    assert mail.outbox == []
    assert "reset link is on its way" in page.content.decode()  # same answer as for anyone


def test_the_profile_ring_counts_what_is_done(make_gym, client):
    grace = member_of(community_gym(make_gym), "0788111111")

    before = client.get(profile_url(grace)).content.decode()
    client.post(
        profile_url(grace),
        {
            "action": "details",
            "gender": "female",
            "date_of_birth": "1995-04-02",
            "emergency_name": "Aline",
            "emergency_phone": "0788333333",
        },
    )
    after = client.get(profile_url(grace)).content.decode()

    assert "0/5" in before or "1/5" in before
    assert "3/5" in after and "Complete your profile" in after
