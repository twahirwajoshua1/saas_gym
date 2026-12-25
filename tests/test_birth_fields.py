"""Date of birth: day and year typed, month picked by name (decision 0059)."""

from datetime import date

import pytest
from django.utils import timezone

from apps.members.forms import BirthFields


def read(day, month, year, **more):
    form = BirthFields(data={"dob_day": day, "dob_month": month, "dob_year": year, **more})
    form.is_valid()
    cleaned = form.clean_birth(dict(form.cleaned_data))
    return cleaned, form.errors


@pytest.mark.parametrize("day", ["8", "08"])
def test_a_day_with_or_without_a_leading_zero_works(day):
    cleaned, errors = read(day, "3", "1996")
    assert cleaned["date_of_birth"] == date(1996, 3, 8) and not errors


@pytest.mark.parametrize(
    ("day", "month", "year", "field", "says"),
    [
        ("31", "2", "1995", "dob_day", "does not exist"),
        ("14", "8", "95", "dob_year", "in full"),
        ("14", "", "1995", "dob_year", "choose the month"),
        ("40", "8", "1995", "dob_day", "less than or equal"),
        ("1", "1", str(timezone.localdate().year + 1), "dob_year", "in full"),
    ],
)
def test_a_wrong_date_is_explained(day, month, year, field, says):
    cleaned, errors = read(day, month, year)
    assert cleaned["date_of_birth"] is None
    assert says in " ".join(errors[field])


def test_the_parent_tick_counts_only_for_somebody_under_18():
    young = timezone.localdate().year - 15
    assert read("1", "1", str(young), parent_consent="on")[0]["parent_consent"] is True
    assert read("1", "1", "1990", parent_consent="on")[0]["parent_consent"] is False


def test_the_page_shows_a_day_box_a_month_list_and_a_year_box():
    from django.template.loader import render_to_string

    html = render_to_string("members/_join_birth.html", {"form": BirthFields()})
    assert 'name="dob_day" type="text" inputmode="numeric"' in html
    assert '<select name="dob_month"' in html and "August" in html
    assert 'name="dob_year" type="text" inputmode="numeric"' in html
