"""The weekly backup restore test is recorded and warned about (decision 0074)."""

from datetime import timedelta

import pytest
from django.core.management import call_command
from django.utils import timezone

from apps.core.models import JobRun
from apps.platformadmin import jobs

pytestmark = pytest.mark.django_db


def test_no_test_yet_is_a_warning():
    assert "No backup has been test-restored yet" in jobs.restore_warning()


def test_a_good_test_clears_the_warning_and_a_failed_one_shouts():
    call_command("record_restore_test", "--ok", "Restored x: 153 tables")
    assert jobs.restore_warning() == ""
    call_command("record_restore_test", "--failed", "pg_restore stopped")
    assert "FAILED" in jobs.restore_warning()


def test_an_old_test_is_a_warning():
    jobs.record_restore_test(ok=True, summary="fine")
    JobRun.objects.filter(name=jobs.RESTORE_TEST).update(
        finished_at=timezone.now() - timedelta(days=10)
    )
    assert "10 days" in jobs.restore_warning()
