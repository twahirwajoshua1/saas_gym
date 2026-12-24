"""The phone's plan chooser on the joining page (decision 0055)."""

from types import SimpleNamespace as Thing

from apps.memberapp.templatetags.pictures import periods


def cell(sold):
    return Thing(can_pick=sold, can_pick_day=False)


def test_monthly_opens_first_when_it_sells_something():
    rows = [Thing(cells=[cell(True), cell(True), cell(False)])]
    sold = periods(rows, ["Day pass", "Monthly", "Annual"])
    assert sold == {"counts": [1, 1, 0], "start": 2}


def test_without_monthly_the_first_period_that_sells_opens():
    rows = [Thing(cells=[cell(False), cell(False), cell(True)])]
    assert periods(rows, ["Day pass", "Monthly", "Annual"])["start"] == 3


def test_nothing_sold_still_opens_a_tab():
    assert periods([], ["Day pass"]) == {"counts": [0], "start": 1}
