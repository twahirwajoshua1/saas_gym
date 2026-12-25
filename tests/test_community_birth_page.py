"""The community's birthday page uses the joining fields: day box, month list, year box (0059)."""

from datetime import date

import pytest

from apps.members.models import Member
from tests.community_support import community_gym, member_of, url


@pytest.fixture
def alpha(make_gym):
    return community_gym(make_gym)


@pytest.fixture
def grace(alpha):
    return member_of(alpha, "0788111111", born=None)


def test_somebody_without_a_birthday_is_asked_with_the_same_fields_as_joining(grace, client):
    page = client.get(url("birth", grace)).content.decode()
    assert 'name="dob_day" type="text" inputmode="numeric"' in page
    assert '<select name="dob_month"' in page
    assert 'name="dob_year" type="text" inputmode="numeric"' in page


def test_the_birthday_is_kept_and_the_community_opens(grace, client):
    answer = client.post(
        url("birth", grace), {"dob_day": "8", "dob_month": "3", "dob_year": "1996"}
    )
    assert answer.status_code == 302
    assert Member.objects.get(pk=grace.pk).date_of_birth == date(1996, 3, 8)


def test_a_wrong_date_is_explained_and_nothing_is_kept(grace, client):
    page = client.post(url("birth", grace), {"dob_day": "31", "dob_month": "2", "dob_year": "1996"})
    assert "does not exist" in page.content.decode()
    assert Member.objects.get(pk=grace.pk).date_of_birth is None
