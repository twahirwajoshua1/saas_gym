"""The nightly job: safe to repeat, recorded, and loud when it has not run."""

from datetime import timedelta
from unittest import mock

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.urls import reverse
from django.utils import timezone

from apps.accounts import services as accounts
from apps.community import social
from apps.community.models import CrewInvite, PostView, Profile
from apps.core.models import JobRun
from apps.platformadmin import jobs
from tests.community_support import community_gym, into_community, member_of
from tests.conftest import TEST_PASSWORD

pytestmark = pytest.mark.django_db


@pytest.fixture
def admin_user():
    return accounts.create_platform_admin(
        full_name="Platform Owner", phone="0788999999", password=TEST_PASSWORD
    )


@pytest.fixture
def alpha(make_gym):
    return community_gym(make_gym)


def old_invite(alpha, client):
    for n, name in enumerate(("grace", "peter")):
        into_community(client, member_of(alpha, f"078811111{n}", name.title()), name)
    crew = social.create_crew(Profile.objects.get(username="grace"), "Early birds")
    social.invite(
        Profile.objects.get(username="grace"), crew, Profile.objects.get(username="peter")
    )
    CrewInvite.objects.update(created_at=timezone.now() - timedelta(days=9))


def test_a_run_does_the_housekeeping_and_is_recorded(alpha, client):
    old_invite(alpha, client)

    run = jobs.run_nightly()

    assert run.ok is True and run.finished_at is not None
    assert not CrewInvite.objects.exists()
    assert "Removed 1 lapsed crew invitations." in run.summary
    assert JobRun.objects.count() == 1


def test_running_it_twice_changes_nothing_the_second_time(alpha, client):
    old_invite(alpha, client)
    jobs.run_nightly()

    second = jobs.run_nightly()

    assert second.ok is True
    assert "Removed 0 lapsed crew invitations." in second.summary


def test_one_failing_step_does_not_stop_the_others(alpha, client):
    old_invite(alpha, client)

    with mock.patch.object(jobs.challenges, "forget_old_views", side_effect=RuntimeError("boom")):
        run = jobs.run_nightly()

    assert run.ok is False
    assert "Community views: FAILED" in run.summary
    assert not CrewInvite.objects.exists()  # the next step still ran


def test_the_command_runs_and_fails_loudly_when_a_step_failed(alpha):
    call_command("run_nightly")
    assert JobRun.objects.get().ok is True

    with mock.patch.object(jobs.social, "forget_old_invites", side_effect=RuntimeError("boom")):
        with pytest.raises(CommandError):
            call_command("run_nightly")

    assert JobRun.objects.filter(ok=False).count() == 1


def test_the_warning_appears_after_26_hours_without_a_good_run():
    assert "never run" in jobs.late_warning()

    run = jobs.run_nightly()
    assert jobs.late_warning() == ""
    assert jobs.late_warning(run.finished_at + timedelta(hours=25)) == ""
    assert "27 hours" in jobs.late_warning(run.finished_at + timedelta(hours=27, minutes=5))


def test_a_failed_run_does_not_clear_the_warning():
    good = jobs.run_nightly()
    with mock.patch.object(jobs.social, "forget_old_invites", side_effect=RuntimeError("boom")):
        jobs.run_nightly()

    assert jobs.last_success().pk == good.pk


def test_the_platform_pages_show_the_warning_and_the_list_of_runs(admin_user, client):
    client.force_login(admin_user)
    page = client.get(reverse("platformadmin:nightly")).content.decode()
    assert "never run successfully" in page and "It has not run yet." in page

    jobs.run_nightly()
    page = client.get(reverse("platformadmin:nightly")).content.decode()
    assert "never run successfully" not in page and "OK" in page
    assert "Removed 0 lapsed crew invitations." in page


def test_old_view_records_lose_their_names(alpha, client):
    from apps.community import posts

    for n, name in enumerate(("grace", "peter")):
        into_community(client, member_of(alpha, f"078811111{n}", name.title()), name)
    post = posts.create_post(
        Profile.objects.get(username="grace"), kind="tip", topic="training", text="Tip"
    )
    PostView.objects.create(post=post, profile=Profile.objects.get(username="peter"))
    PostView.objects.update(opened_at=timezone.now() - timedelta(days=400))

    jobs.run_nightly()

    assert PostView.objects.get().profile is None
