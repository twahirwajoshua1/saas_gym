"""
Empty everything the community and the gym finder hold. Part of "wipe the sample data
before the first real gym": whatever does that wipe must call this, so no sample
profile, post, message or finder entry survives into a real installation.
"""

from django.apps import apps
from django.db import transaction

from apps.gyms.models import PublicListing


def community_models() -> list:
    """Every table the community owns (so a new one cannot be forgotten)."""
    return list(apps.get_app_config("community").get_models())


@transaction.atomic
def wipe_community() -> dict:
    """Delete every community row and every gym-finder listing. Returns how many of each."""
    removed = {}
    # Posts and profiles last: other tables point at them, and a post is protected from a
    # careless delete. Challenge entries go before the challenges they answer.
    last = {"community.Post", "community.Profile"}
    for model in community_models():
        if model._meta.label not in last:
            removed[model._meta.label] = model.objects.all().delete()[0]
    post = apps.get_model("community", "Post")
    removed["community.Post"] = post.objects.filter(challenge__isnull=False).delete()[0]
    removed["community.Post"] += post.objects.all().delete()[0]
    profile = apps.get_model("community", "Profile")
    removed["community.Profile"] = profile.objects.all().delete()[0]
    removed[PublicListing._meta.label] = PublicListing.objects.all().delete()[0]
    return removed
