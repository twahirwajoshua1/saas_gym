"""Backups kept longer, locked copies, and the email when a backup goes wrong (0076)."""

import os
from datetime import timedelta

import pytest
from django.core import mail
from django.core.management import CommandError, call_command
from django.utils import timezone

from apps.accounts.models import AlertAddress, User
from apps.core.models import JobRun
from apps.platformadmin import backups, jobs

PHRASE = "ABCDE-FGHJK-LMNPQ-RSTUV-WXYZ2-34567"


@pytest.fixture
def small_chunks(monkeypatch):
    # Many pieces even for a small file, so the piece-by-piece locking is exercised.
    monkeypatch.setattr(backups, "CHUNK", 1000)


@pytest.mark.parametrize("size", [0, 1, 999, 1000, 1001, 5500])
def test_a_locked_copy_opens_to_exactly_the_original(tmp_path, small_chunks, size):
    original = tmp_path / "gymos.dump"
    original.write_bytes(os.urandom(size))
    locked = tmp_path / "out" / "gymos.dump.enc"
    digest = backups.lock_file(original, locked, PHRASE)
    assert original.read_bytes() not in locked.read_bytes() or size == 0
    back = tmp_path / "back.dump"
    assert backups.unlock_file(locked, back, PHRASE) == digest
    assert back.read_bytes() == original.read_bytes()
    assert not list(tmp_path.rglob("*.partial"))


def test_the_wrong_passphrase_opens_nothing_and_writes_nothing(tmp_path):
    original = tmp_path / "gymos.dump"
    original.write_bytes(b"members and payments")
    locked = tmp_path / "gymos.dump.enc"
    backups.lock_file(original, locked, PHRASE)
    with pytest.raises(backups.BackupLockError, match="wrong passphrase"):
        backups.unlock_file(locked, tmp_path / "back.dump", "not-the-right-passphrase-at-all")
    assert not (tmp_path / "back.dump").exists()


def test_a_changed_or_cut_off_copy_is_noticed(tmp_path, small_chunks):
    original = tmp_path / "gymos.dump"
    original.write_bytes(os.urandom(3500))
    locked = tmp_path / "gymos.dump.enc"
    backups.lock_file(original, locked, PHRASE)
    whole = locked.read_bytes()

    changed = bytearray(whole)
    changed[200] ^= 1
    locked.write_bytes(bytes(changed))
    with pytest.raises(backups.BackupLockError):
        backups.check_file(locked, PHRASE)

    # Cut off after a whole piece: the end mark is missing.
    first_piece_end = backups._HEADER + 4 + 1000 + 16
    locked.write_bytes(whole[:first_piece_end])
    with pytest.raises(backups.BackupLockError, match="cut off"):
        backups.check_file(locked, PHRASE)

    locked.write_bytes(whole + b"x")
    with pytest.raises(backups.BackupLockError, match="extra data"):
        backups.check_file(locked, PHRASE)

    locked.write_bytes(b"not a backup")
    with pytest.raises(backups.BackupLockError, match="not a locked"):
        backups.check_file(locked, PHRASE)


def test_no_copy_is_locked_without_a_proper_passphrase(tmp_path, settings):
    original = tmp_path / "gymos.dump"
    original.write_bytes(b"x")
    settings.GYMOS_BACKUP_PASSPHRASE = ""
    with pytest.raises(backups.BackupLockError, match="not set"):
        backups.lock_file(original, tmp_path / "a.enc")
    settings.GYMOS_BACKUP_PASSPHRASE = "too-short"
    with pytest.raises(backups.BackupLockError, match="too short"):
        backups.lock_file(original, tmp_path / "a.enc")
    assert not (tmp_path / "a.enc").exists()


def test_the_command_locks_checks_and_unlocks(tmp_path, settings, capsys):
    settings.GYMOS_BACKUP_PASSPHRASE = PHRASE
    original = tmp_path / "gymos.dump"
    original.write_bytes(b"a backup")
    call_command("backup_file", "lock", str(original), str(tmp_path / "g.enc"))
    call_command("backup_file", "check", str(tmp_path / "g.enc"))
    call_command("backup_file", "unlock", str(tmp_path / "g.enc"), str(tmp_path / "g.dump"))
    assert (tmp_path / "g.dump").read_bytes() == b"a backup"
    settings.GYMOS_BACKUP_PASSPHRASE = PHRASE.replace("A", "B")
    with pytest.raises(CommandError, match="wrong passphrase"):
        call_command("backup_file", "check", str(tmp_path / "g.enc"))


def test_a_new_passphrase_is_long_and_easy_to_copy():
    made = backups.new_passphrase()
    assert len(made) >= backups.PASSPHRASE_MIN
    assert not set(made) & set("O0I1l")
    assert made != backups.new_passphrase()


@pytest.fixture
def mailbox(db, settings):
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    settings.EMAIL_HOST = "smtp.example.rw"
    settings.DEFAULT_FROM_EMAIL = "alerts@example.rw"
    AlertAddress.objects.create(email="team@example.rw")


def test_a_failed_backup_is_emailed_and_warned_about(mailbox):
    call_command("record_backup", "--step", "backup", "--failed", "BACKUP FAILED: disk full")
    assert len(mail.outbox) == 1
    assert "nightly backup FAILED" in mail.outbox[0].subject
    assert "disk full" in mail.outbox[0].body
    assert mail.outbox[0].to == ["team@example.rw"]
    assert "The last run of the nightly backup FAILED." in backups.warnings()


def test_a_good_backup_and_copy_clear_the_warnings_without_email(mailbox):
    assert any("No backup has been recorded" in w for w in backups.warnings())
    assert any("only on this server" in w for w in backups.warnings())
    call_command("record_backup", "--step", "backup", "--ok", "Backup written")
    call_command("record_backup", "--step", "copy", "--ok", "Locked copies in place")
    assert backups.warnings() == []
    assert mail.outbox == []


def test_a_failed_copy_and_a_failed_restore_test_are_emailed(mailbox):
    backups.record("copy", ok=False, summary="COPY FAILED: the second place is not reachable")
    jobs.record_restore_test(ok=False, summary="Only 3 tables came back")
    subjects = [m.subject for m in mail.outbox]
    assert any("second place FAILED" in s for s in subjects)
    assert any("restore test FAILED" in s for s in subjects)


def test_the_nightly_job_emails_when_a_backup_was_missed(mailbox):
    backups.record("backup", ok=True, summary="fine")
    backups.record("copy", ok=True, summary="fine")
    JobRun.objects.filter(name=backups.BACKUP).update(
        finished_at=timezone.now() - timedelta(hours=50)
    )
    run = jobs.run_nightly()
    assert "has not succeeded for 50 hours" in run.summary
    assert any("missed" in m.subject for m in mail.outbox)


def test_without_a_mailbox_nothing_is_pretended(db, settings):
    settings.EMAIL_HOST = ""
    AlertAddress.objects.create(email="team@example.rw")
    assert backups.tell_the_team("x", "y") is False
    assert mail.outbox == []


@pytest.fixture
def platform_user(make_gym):
    staff = make_gym("Platform Home", "0788000099", owner_name="Platform Admin")
    User.objects.filter(pk=staff.user.pk).update(is_staff=True)
    return User.objects.get(pk=staff.user.pk)


def test_the_nightly_page_shows_backups_and_copies(client, platform_user):
    backups.record("backup", ok=True, summary="Backup written: gymos-1.dump (1.4 MB)")
    client.force_login(platform_user)
    page = client.get("/platform/nightly/").content.decode()
    assert "Backup written: gymos-1.dump" in page
    assert "Locked copies in the second place" in page
    assert "no locked copy in a second place yet" in page
