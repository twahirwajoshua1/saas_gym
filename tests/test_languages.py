"""English, Kinyarwanda and French (decision 0075)."""

from pathlib import Path

import pytest
from django.conf import settings
from django.urls import reverse
from django.utils import translation

pytestmark = pytest.mark.django_db


def test_the_three_languages_are_offered_and_compiled():
    assert [code for code, _ in settings.LANGUAGES] == ["en", "rw", "fr"]
    for code in ("rw", "fr"):
        assert (Path(settings.BASE_DIR) / "locale" / code / "LC_MESSAGES" / "django.mo").exists()


@pytest.mark.parametrize(("code", "word"), [("rw", "Ahabanza"), ("fr", "Accueil"), ("en", "Home")])
def test_member_words_follow_the_chosen_language(code, word):
    with translation.override(code):
        assert translation.gettext("Home") == word


def test_choosing_a_language_is_remembered(client):
    response = client.post(reverse("set_language"), {"language": "rw", "next": "/"})
    assert response.cookies[settings.LANGUAGE_COOKIE_NAME].value == "rw"
