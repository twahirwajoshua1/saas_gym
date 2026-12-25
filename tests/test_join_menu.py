"""The joining page's prices as a menu by length, with search (decision 0057)."""

from types import SimpleNamespace as Thing

from apps.members.services import join_menu


def cell(key, price, *, package=None, service=None, timetable=False, popular=False):
    return Thing(
        key=key,
        price_rwf=price,
        was_rwf=None,
        popular=popular,
        package=package,
        service=service,
        has_timetable=timetable,
        can_pick=package is not None and key != "day",
        can_pick_day=key == "day" and service is not None and bool(price),
    )


def offer(**parts):
    base = {"facility_rows": [], "package_rows": [], "massages": [], "tickets": [], "other": []}
    return {**base, **parts}


SWIM = Thing(public_id="swim-day")
SWIM_MONTH = Thing(public_id="swim-month")
ALL_DAY = Thing(public_id="all-day")
ALL_MONTH = Thing(public_id="all-month")
ALL_YEAR = Thing(public_id="all-year")


def keys(menu):
    return [tab["key"] for tab in menu["tabs"]]


def test_only_lengths_the_gym_sells_get_a_tab_and_it_opens_on_monthly():
    menu = join_menu(
        offer(
            facility_rows=[
                Thing(
                    name="Swimming",
                    cells=[
                        cell("day", 6000, service=SWIM),
                        cell("month", 42000, package=SWIM_MONTH),
                        cell("quarter", None),
                        cell("year", None),
                    ],
                )
            ]
        )
    )
    assert keys(menu) == ["day", "month"]  # no empty 3 months or Year
    assert menu["start"] == "month"


def test_without_monthly_prices_it_opens_on_the_first_tab():
    menu = join_menu(
        offer(facility_rows=[Thing(name="Sauna", cells=[cell("day", 6000, service=SWIM)])])
    )
    assert menu["start"] == "day"


def test_a_massage_is_a_session_and_a_package_appears_once_with_all_its_prices():
    menu = join_menu(
        offer(
            package_rows=[
                Thing(
                    name="All facilities",
                    cells=[
                        cell("day", 5000, package=ALL_DAY),
                        cell("month", 30000, package=ALL_MONTH),
                        cell("year", 480000, package=ALL_YEAR),
                    ],
                )
            ],
            massages=[{"name": "Swedish", "price_rwf": 12000, "minutes": 30, "type_id": "t1"}],
        )
    )
    tabs = {tab["key"]: tab for tab in menu["tabs"]}
    assert [s["title"] for s in tabs["day"]["sections"]] == ["Massage", "Packages"]
    assert tabs["day"]["sections"][0]["rows"][0]["unit"] == "session"
    cards = tabs["packages"]["cards"]
    assert len(cards) == 1 and [p["unit"] for p in cards[0]["prices"]] == ["day", "month", "year"]
    # A one-day package is shown, but paid at reception, as before.
    assert cards[0]["prices"][0]["at_desk"] and "pick" not in cards[0]["prices"][0]
    assert cards[0]["prices"][1]["pick"] == "all-month"


def test_search_words_know_other_names():
    menu = join_menu(
        offer(facility_rows=[Thing(name="Swimming", cells=[cell("day", 6000, service=SWIM)])])
    )
    row = menu["tabs"][0]["sections"][0]["rows"][0]
    assert row["names"] == "swimming swimming"
    for word in ("pool", "piscine", "koga"):
        assert word in row["words"]
