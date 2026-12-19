"""
The one design rule of the community: its tables are shared, so they must never
be gym-owned and must never hold a phone, an email, a payment, a membership or a
card link. These tests fail if somebody breaks that.
"""

import pytest
from django.apps import apps

from apps.gyms.models import GymOwnedModel

FORBIDDEN_WORDS = ("phone", "email", "payment", "membership", "card_token")


def community_models():
    return list(apps.get_app_config("community").get_models())


def test_there_are_community_models_to_check():
    assert community_models()


@pytest.mark.parametrize("model", community_models(), ids=lambda m: m.__name__)
def test_a_community_table_is_never_gym_owned(model):
    assert not issubclass(model, GymOwnedModel)


@pytest.mark.parametrize("model", community_models(), ids=lambda m: m.__name__)
def test_a_community_table_copies_no_private_gym_data(model):
    for field in model._meta.get_fields():
        for word in FORBIDDEN_WORDS:
            assert word not in field.name.lower(), f"{model.__name__}.{field.name}"


def test_the_gym_isolation_test_still_covers_every_gym_owned_table():
    gym_owned = [
        m for m in apps.get_models() if issubclass(m, GymOwnedModel) and not m._meta.abstract
    ]
    assert gym_owned
    # tests/test_row_level_security.py walks exactly this list and checks each has a policy.
    import tests.test_row_level_security as rls

    assert rls.GymOwnedModel is GymOwnedModel
    assert not any(m._meta.app_label == "community" for m in gym_owned)
