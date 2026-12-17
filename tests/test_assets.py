"""Style and script links carry a fingerprint, so an update is fetched at once."""

import re

import pytest
from django.template import Context, Template

pytestmark = pytest.mark.django_db


def test_a_style_file_gets_a_fingerprint_that_follows_its_contents():
    html = Template("{% load assets %}{% asset 'css/portal.css' %}").render(Context())

    assert re.fullmatch(r"/static/css/portal\.css\?v=[0-9a-f]{8}", html)


def test_a_missing_file_still_gives_a_plain_address():
    html = Template("{% load assets %}{% asset 'css/nothing-here.css' %}").render(Context())

    assert html == "/static/css/nothing-here.css"


def test_the_join_page_links_its_style_with_a_fingerprint(make_gym, client):
    gym = make_gym("Alpha Fitness", "0788000001", "Aline Uwase").gym

    page = client.get(f"/gym/join/{gym.public_id}/").content.decode()

    assert re.search(r"portal\.css\?v=[0-9a-f]{8}", page)
