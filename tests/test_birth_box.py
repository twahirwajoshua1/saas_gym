"""Date of birth typed as eight numbers in one box (decision 0058)."""

from datetime import date

import pytest
from django.utils import timezone

from apps.members.forms import BirthFields


def read(typed, **more):
    form = BirthFields(data={"dob": typed, **more})
    form.is_valid()
    cleaned = form.clean_birth(dict(form.cleaned_data))
    return cleaned, form.errors


@pytest.mark.parametrize(
    "typed", ["14081995", "14/08/1995", "14 / 08 / 1995", "14 8 1995", "14-08-1995"]
)
def test_the_ways_people_type_a_birthday_all_work(typed):
    cleaned, errors = read(typed)
    assert cleaned["date_of_birth"] == date(1995, 8, 14) and not errors


@pytest.mark.parametrize(
    ("typed", "says"),
    [
        ("31021995", "does not exist"),
        ("140895", "year in full"),
        ("1408", "for example"),
        (f"0101{timezone.localdate().year + 1}", "future"),
    ],
)
def test_a_wrong_date_is_explained(typed, says):
    cleaned, errors = read(typed)
    assert cleaned["date_of_birth"] is None
    assert says in " ".join(errors["dob"])


def test_the_parent_tick_counts_only_for_somebody_under_18():
    young = date.today().replace(year=date.today().year - 15).strftime("%d%m%Y")
    cleaned, _ = read(young, parent_consent="on")
    assert cleaned["parent_consent"] is True
    cleaned, _ = read("14081995", parent_consent="on")
    assert cleaned["parent_consent"] is False


def test_the_three_old_fields_still_work_when_a_page_fills_them():
    form = BirthFields(data={"dob_day": "14", "dob_month": "8", "dob_year": "1995"})
    form.is_valid()
    assert form.clean_birth(dict(form.cleaned_data))["date_of_birth"] == date(1995, 8, 14)
    assert form.dob_text == "14 / 08 / 1995"
