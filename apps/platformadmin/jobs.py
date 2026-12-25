"""
The nightly job: the housekeeping that must happen on its own, without anybody pressing
a button. One command (`python manage.py run_nightly`) is started once a night by the
server's scheduler (Windows Task Scheduler). Three habits keep it safe:

1. Every step is safe to run twice, so a repeated or restarted run breaks nothing.
2. Every run is written down (start, finish, ok or failed, one line per step).
3. If there has been no successful run for 26 hours, the platform pages say so.

A step that fails does not stop the others; the run is marked failed and the command
exits with an error so the scheduler shows it as failed too.
"""

import logging
from datetime import timedelta

from django.utils import timezone

from apps.accounts.models import SignInEvent
from apps.coins import earning
from apps.community import challenges, social
from apps.core.models import JobRun
from apps.corporate import services as corporate
from apps.platformadmin import backups

log = logging.getLogger(__name__)

NAME = "nightly"
LATE_AFTER = timedelta(hours=26)
SIGN_IN_LOG_KEEP = timedelta(days=366)


def _forget_old_views() -> str:
    return f"Forgot who opened {challenges.forget_old_views()} old views."


def _forget_old_invites() -> str:
    return f"Removed {social.forget_old_invites()} lapsed crew invitations."


def _prune_sign_in_log() -> str:
    cutoff = timezone.now() - SIGN_IN_LOG_KEEP
    removed, _ = SignInEvent.objects.filter(created_at__lt=cutoff).delete()
    return f"Removed {removed} sign-in log entries older than 12 months."


def _settle_coins() -> str:
    done = earning.settle(timezone.localdate())
    return f"Added {done.added} coin entries, reversed {done.reversed}."


def _contract_reminders() -> str:
    return f"Sent {corporate.send_contract_reminders()} contract-ending reminders."


# (name, step). Add a step here and it runs every night.
STEPS = [
    ("Community views", _forget_old_views),
    ("Crew invitations", _forget_old_invites),
    ("Sign-in log", _prune_sign_in_log),
    ("Coins", _settle_coins),
    ("Contracts ending", _contract_reminders),
    ("Backups", backups.nightly_check),
]


def run_nightly() -> JobRun:
    """Run every step once and record the run. Returns the finished record."""
    run = JobRun.objects.create(name=NAME)
    lines, all_ok = [], True
    for label, step in STEPS:
        try:
            lines.append(f"{label}: {step()}")
        except Exception as problem:
            all_ok = False
            log.exception("Nightly step failed: %s", label)
            lines.append(f"{label}: FAILED ({type(problem).__name__})")
    run.summary = "\n".join(lines)
    run.ok = all_ok
    run.finished_at = timezone.now()
    run.save(update_fields=["summary", "ok", "finished_at"])
    return run


def last_success() -> JobRun | None:
    return JobRun.objects.filter(name=NAME, ok=True).order_by("-finished_at").first()


def late_warning(now=None) -> str:
    """Words for the platform pages when the nightly job has not succeeded for 26 hours."""
    now = now or timezone.now()
    good = last_success()
    if good is None:
        return "The nightly job has never run successfully on this server."
    if now - good.finished_at > LATE_AFTER:
        hours = int((now - good.finished_at).total_seconds() // 3600)
        return f"The nightly job has not run successfully for {hours} hours."
    return ""


def recent_runs(limit: int = 30):
    return JobRun.objects.filter(name=NAME)[:limit]


# --- The backup restore test (decision 0074) ----------------------------------------

RESTORE_TEST = "restore_test"
RESTORE_TEST_EVERY = timedelta(days=8)  # weekly, with a day's slack


def record_restore_test(*, ok: bool, summary: str) -> JobRun:
    """Written by scripts/windows/restore-test.ps1 (or restore-test.sh) after each try."""
    now = timezone.now()
    run = JobRun.objects.create(
        name=RESTORE_TEST, finished_at=now, ok=ok, summary=(summary or "")[:4000]
    )
    if not ok:
        backups.tell_the_team("the backup restore test FAILED", summary or "No details.")
    return run


def restore_tests(limit: int = 10):
    return JobRun.objects.filter(name=RESTORE_TEST)[:limit]


def restore_warning(now=None) -> str:
    """Words for the platform pages when backups have not been proven to restore lately."""
    now = now or timezone.now()
    last = JobRun.objects.filter(name=RESTORE_TEST).order_by("-finished_at").first()
    if last is None:
        return "No backup has been test-restored yet. Schedule scripts\\windows\\restore-test.ps1."
    if not last.ok:
        return "The last backup restore test FAILED. See the nightly page."
    if now - last.finished_at > RESTORE_TEST_EVERY:
        return f"No backup restore test for {(now - last.finished_at).days} days."
    return ""
