"""Community, stage 8: the sample links are valid, and the wipe empties everything."""

import pytest
from django.apps import apps

from apps.community import challenges, moderation, posts, social
from apps.community.links import parse_link
from apps.community.management.commands.create_sample_community import SAMPLE_LINKS
from apps.community.models import Profile
from apps.community.wipe import community_models, wipe_community
from apps.gyms.models import PublicListing
from tests.community_support import community_gym, into_community, member_of

pytestmark = pytest.mark.django_db


def test_every_sample_link_is_understood_and_there_are_enough_of_them():
    kinds = {}
    for group, links in SAMPLE_LINKS.items():
        for link in links:
            kinds.setdefault(parse_link(link).kind, []).append(group)

    assert len(SAMPLE_LINKS["youtube"]) + len(SAMPLE_LINKS["youtube_short"]) >= 6
    assert "/shorts/" in SAMPLE_LINKS["youtube_short"][0]
    assert {"youtube", "instagram", "facebook", "tiktok"} <= set(kinds)


def test_the_wipe_removes_every_community_table_and_the_gym_finder(make_gym, client):
    alpha = community_gym(make_gym)
    for phone, name in (("0788111111", "grace"), ("0788111112", "peter")):
        member = member_of(alpha, phone, name.title())
        into_community(client, member, name)
    grace, peter = (Profile.objects.get(username=n) for n in ("grace", "peter"))
    tip = posts.create_post(grace, kind="tip", topic="training", text="Stretch")
    challenge = challenges.create_challenge(grace, topic="training", text="Push-ups", unit="reps")
    challenges.enter_challenge(peter, challenge, result=20)
    social.request_crew(grace, peter)
    social.accept_crew(peter, grace)
    social.send_message(grace, peter, "hello")
    moderation.report(peter, post=tip, reason="spam")
    PublicListing.objects.create(gym=alpha.gym, name="Alpha Fitness", site_slug="alpha")
    assert PublicListing.objects.count() == 1

    wipe_community()

    for model in community_models():
        assert model.objects.count() == 0, model._meta.label
    assert PublicListing.objects.count() == 0


def test_the_wipe_knows_about_every_model_the_community_app_defines():
    labels = {m._meta.label for m in community_models()}
    defined = {m._meta.label for m in apps.get_app_config("community").get_models()}
    assert labels == defined and "community.WeekTally" in labels and "community.Report" in labels
