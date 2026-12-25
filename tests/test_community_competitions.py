"""Community, stage 7: tallies, streaks, hide my activity, boards, crew figures."""

import re
from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.attendance import services as attendance
from apps.classes.models import Booking, ClassSession, ClassType
from apps.community import competitions, social
from apps.community.models import Profile, WeekTally
from apps.gyms.models import Branch
from apps.members.models import Member
from apps.training.models import BodyGoal, WeightLog
from tests.community_support import community_gym, into_community, make_crew, member_of

pytestmark = pytest.mark.django_db


@pytest.fixture
def alpha(make_gym):
    return community_gym(make_gym)


@pytest.fixture
def bravo(make_gym):
    return community_gym(make_gym, "Bravo Fitness", "0788000002")


def P(name) -> Profile:
    return Profile.objects.get(username=name)


def person(staff, client, phone, username):
    member = member_of(staff, phone, username.title())
    into_community(client, member, username)
    return member


def tally(name, gym, day):
    WeekTally.objects.get_or_create(profile=P(name), gym=gym, day=day)


def monday():
    return competitions.week_start(timezone.localdate())


# --- The tally ---


def test_a_check_in_writes_one_tally_row_and_a_second_the_same_day_adds_none(alpha, client):
    member = person(alpha, client, "0788111111", "grace")

    attendance.check_in(by=alpha.assignment, member=member)
    attendance.check_in(by=alpha.assignment, member=member)

    row = WeekTally.objects.get()
    assert (row.profile_id, row.gym_id, row.day) == (
        P("grace").pk,
        alpha.gym.pk,
        timezone.localdate(),
    )


def test_the_tally_holds_only_profile_day_and_gym():
    names = {f.name for f in WeekTally._meta.get_fields()}
    assert names == {"id", "profile", "day", "gym"}


def test_a_visit_by_someone_with_no_community_profile_writes_nothing(alpha):
    member = member_of(alpha, "0788111111", "No Profile")

    attendance.check_in(by=alpha.assignment, member=member)

    assert WeekTally.objects.count() == 0


# --- Streaks ---


def test_weeks_in_a_row_count_and_a_missed_week_resets(alpha, client):
    person(alpha, client, "0788111111", "grace")
    this = monday()
    for weeks_back in (0, 1, 2):  # three weeks, two visits each
        tally("grace", alpha.gym, this - timedelta(weeks=weeks_back))
        tally("grace", alpha.gym, this - timedelta(weeks=weeks_back, days=-2))
    assert competitions.streak(P("grace")) == 3

    # a gap: only one visit three weeks ago breaks the chain behind it
    tally("grace", alpha.gym, this - timedelta(weeks=4))
    tally("grace", alpha.gym, this - timedelta(weeks=4, days=-1))
    assert competitions.streak(P("grace")) == 3


def test_a_week_in_progress_never_breaks_the_streak_and_rest_days_are_fine(alpha, client):
    person(alpha, client, "0788111111", "grace")
    this = monday()
    for weeks_back in (1, 2):  # two full weeks of exactly two visits, with rest days between
        tally("grace", alpha.gym, this - timedelta(weeks=weeks_back))
        tally("grace", alpha.gym, this - timedelta(weeks=weeks_back, days=-4))

    assert competitions.streak(P("grace"), today=this) == 2  # this week has no visits yet


def test_badges_follow_the_placeholder_levels():
    assert competitions.badges_for(3) == []
    assert competitions.badges_for(4) == [4]
    assert competitions.badges_for(52) == [4, 12, 52]


# --- Hide my activity ---


def friends(alpha, client):
    person(alpha, client, "0788111111", "grace")
    person(alpha, client, "0788111112", "peter")
    person(alpha, client, "0788111113", "amy")
    today = timezone.localdate()
    for name in ("grace", "peter", "amy"):
        tally(name, alpha.gym, today)
    make_crew(P("grace"), P("peter"))


def test_hiding_removes_me_from_boards_and_crew_views_of_others(alpha, client):
    friends(alpha, client)
    competitions.set_hide_activity(P("peter"), True)

    board = competitions.attendance_board(P("grace"), alpha.gym, "week")
    crew = competitions.crew_activity(P("grace"), alpha.gym, [P("grace"), P("peter")])

    assert "peter" not in [r["username"] for r in board["rows"]]
    assert [r["username"] for r in crew["rows"]] == ["grace"]


def test_hiding_also_hides_everyone_elses_figures_from_me(alpha, client):
    friends(alpha, client)
    competitions.set_hide_activity(P("grace"), True)

    board = competitions.attendance_board(P("grace"), alpha.gym, "week")

    assert board["rows"] == [] and not board["visible"]
    assert not competitions.crew_activity(P("grace"), alpha.gym, [P("peter")])["visible"]
    assert not competitions.weight_boards(P("grace"), alpha.gym)["visible"]
    assert not competitions.class_boards(P("grace"), alpha.gym, "week")["visible"]


def test_everyone_sees_their_own_rank_privately_even_when_hidden(alpha, client):
    friends(alpha, client)
    tally("amy", alpha.gym, timezone.localdate() - timedelta(days=0))
    competitions.set_hide_activity(P("grace"), True)

    mine = competitions.attendance_board(P("grace"), alpha.gym, "week")["mine"]

    assert mine["of"] == 3 and mine["rank"] >= 1 and mine["visits"] == 1


# --- Attendance board ---


def test_the_attendance_board_ranks_by_visits_and_shows_usernames_only(alpha, client):
    friends(alpha, client)
    tally("amy", alpha.gym, monday())
    tally("amy", alpha.gym, monday() + timedelta(days=1))

    board = competitions.attendance_board(P("grace"), alpha.gym, "week")

    days = {timezone.localdate(), monday(), monday() + timedelta(days=1)}
    assert board["rows"][0] == {"username": "amy", "count": len(days)}
    for row in board["rows"]:
        assert set(row) == {"username", "count"}


def test_a_board_never_includes_another_gyms_people(alpha, bravo, client):
    friends(alpha, client)
    person(bravo, client, "0788222222", "outsider")
    tally("outsider", bravo.gym, timezone.localdate())

    names = [
        r["username"] for r in competitions.attendance_board(P("grace"), alpha.gym, "week")["rows"]
    ]

    assert "outsider" not in names


# --- Weight boards ---


def weigh(member, kg, day):
    WeightLog.objects.create(gym=member.gym, member=member, kg=Decimal(kg), measured_on=day)


def test_weight_boards_show_percentages_and_goal_progress_never_kilograms(alpha, client):
    grace = person(alpha, client, "0788111111", "grace")
    peter = person(alpha, client, "0788111112", "peter")
    last_month = timezone.localdate().replace(day=1) - timedelta(days=3)
    weigh(grace, "100.0", last_month)
    weigh(grace, "95.0", timezone.localdate())
    BodyGoal.objects.create(gym=alpha.gym, member=grace, target_kg=Decimal("90.0"))
    weigh(peter, "60.0", last_month)
    weigh(peter, "63.0", timezone.localdate())

    boards = competitions.weight_boards(P("grace"), alpha.gym)

    assert boards["loss"] == [{"username": "grace", "pct": Decimal("-5.0"), "goal": 50}]
    assert boards["gain"][0]["username"] == "peter" and boards["gain"][0]["pct"] == Decimal("5.0")
    assert all(set(r) == {"username", "pct", "goal"} for r in boards["loss"] + boards["gain"])


def test_a_single_weigh_in_shows_no_change(alpha, client):
    grace = person(alpha, client, "0788111111", "grace")
    weigh(grace, "80.0", timezone.localdate())

    boards = competitions.weight_boards(P("grace"), alpha.gym)

    assert boards["loss"] == [] and boards["gain"] == []


def test_the_leaderboard_page_never_shows_kilograms(alpha, client):
    grace = person(alpha, client, "0788111111", "grace")
    last_month = timezone.localdate().replace(day=1) - timedelta(days=3)
    weigh(grace, "100.0", last_month)
    weigh(grace, "95.0", timezone.localdate())
    from tests.community_support import url

    page = client.get(url("leaderboards", grace)).content.decode()

    assert "-5.0%" in page and " kg" not in page
    # Neither weight appears as a number of its own. (Random codes on the page,
    # such as link tokens, can contain the digits "95"; those do not count.)
    shown = page.replace("-5.0%", "")
    assert not re.search(r"(?<![\w.%-])(95|100)(\.0)?(?![\w.%])", shown)


# --- Class boards ---


def attend(member, class_name, how_many=1):
    branch = Branch.objects.for_gym(member.gym).first()
    kind, _ = ClassType.objects.get_or_create(gym=member.gym, name=class_name)
    for n in range(how_many):
        session = ClassSession.objects.create(
            gym=member.gym,
            class_type=kind,
            branch=branch,
            held_on=monday() + timedelta(days=n % 3),
            starts_at="18:00",
            minutes=60,
            places=20,
        )
        Booking.objects.create(
            gym=member.gym, session=session, member=member, came_at=timezone.now()
        )


def test_each_class_board_counts_only_that_class(alpha, client):
    grace = person(alpha, client, "0788111111", "grace")
    peter = person(alpha, client, "0788111112", "peter")
    attend(grace, "Spinning", 3)
    attend(peter, "Aerobics", 2)

    boards = {
        b["class_name"]: b["rows"]
        for b in competitions.class_boards(P("grace"), alpha.gym, "week")["boards"]
    }

    assert boards["Spinning"] == [{"username": "grace", "count": 3}]
    assert boards["Aerobics"] == [{"username": "peter", "count": 2}]


# --- Crew ---


def test_crew_totals_and_crew_activity(alpha, client):
    friends(alpha, client)
    tally("peter", alpha.gym, monday())

    activity = competitions.crew_activity(P("grace"), alpha.gym, [P("grace"), P("peter")])

    assert [r["username"] for r in activity["rows"]] == ["grace", "peter"]
    assert activity["rows"][1]["week"] >= 1


def test_the_pages_open_and_the_hide_switch_works(alpha, client):
    from tests.community_support import url

    grace = person(alpha, client, "0788111111", "grace")

    assert client.get(url("leaderboards", grace)).status_code == 200
    crew = social.create_crew(P("grace"), "Early birds")
    assert client.get(url("crew_activity", grace, crew.public_id)).status_code == 200
    client.post(url("hide_activity", grace), {"hide": "1"})
    assert P("grace").hide_activity
    assert "stays private to you too" in client.get(url("leaderboards", grace)).content.decode()
    client.post(url("hide_activity", grace), {})
    assert not P("grace").hide_activity
    assert Member.objects.count() == 1


def test_meetup_reliability_counts_only_gym_places_and_only_the_person_sees_it(alpha, client):
    from apps.community.models import MeetupJoin

    person(alpha, client, "0788111111", "grace")
    person(alpha, client, "0788111112", "peter")
    yesterday = timezone.now() - timedelta(days=1)
    for place, came in (
        ("Alpha Fitness", True),
        ("Alpha Fitness", False),
        ("Some roundabout", False),
    ):
        post = social.create_meetup(
            P("peter"),
            topic="training",
            text="Run",
            starts_at=timezone.now() + timedelta(days=1),
            place=place,
        )
        post.starts_at = yesterday if came else yesterday - timedelta(days=1)
        post.save(update_fields=["starts_at"])
        MeetupJoin.objects.create(profile=P("grace"), post=post)
        if came:
            tally("grace", alpha.gym, timezone.localtime(yesterday).date())

    result = competitions.meetup_reliability(P("grace"))

    assert result == {"joined": 2, "came": 1}
