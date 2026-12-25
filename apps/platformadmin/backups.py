"""
Backups: locking the copies that leave the server, and telling the team when a backup
goes wrong (decision 0076).

The backup scripts (scripts/windows/backup.ps1, copy-backup.ps1, restore-test.ps1) do the
copying. They call `manage.py record_backup` after every run, so the platform pages can
show the result and the team gets an email when something failed.

A copy that leaves the server is locked with a passphrase (BACKUP_PASSPHRASE in .env)
using AES-256-GCM, a standard, well-tested way of locking data. Without the passphrase
the copy cannot be read, and any change to it is noticed. The passphrase must also be
kept OFF the server (written down, in a safe): if the server is lost, it is the only way
to open the copies.
"""

import hashlib
import logging
import os
import secrets
import struct
from datetime import timedelta
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
from django.conf import settings
from django.core.mail import send_mail
from django.utils import timezone

from apps.accounts.models import AlertAddress
from apps.community.moderation import email_is_set_up
from apps.core.models import JobRun

log = logging.getLogger(__name__)

# --- Locking a backup file ------------------------------------------------------------

MAGIC = b"GYMOSBK1"
CHUNK = 1024 * 1024  # locked a megabyte at a time, so big backups never fill the memory
PASSPHRASE_MIN = 20
_SALT = 16
_PREFIX = 7
_HEADER = len(MAGIC) + _SALT + _PREFIX


class BackupLockError(Exception):
    """The passphrase is missing or wrong, or the locked file is damaged or changed."""


def passphrase() -> str:
    found = (getattr(settings, "GYMOS_BACKUP_PASSPHRASE", "") or "").strip()
    if not found:
        raise BackupLockError(
            "BACKUP_PASSPHRASE is not set in .env. Make one with "
            "'python manage.py backup_file new-passphrase', write it down and keep it in a safe."
        )
    if len(found) < PASSPHRASE_MIN:
        raise BackupLockError(f"BACKUP_PASSPHRASE is too short (at least {PASSPHRASE_MIN}).")
    return found


def new_passphrase() -> str:
    """Easy to copy onto paper: six groups of five letters and digits, no look-alikes."""
    letters = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "-".join("".join(secrets.choice(letters) for _ in range(5)) for _ in range(6))


def _key(phrase: str, salt: bytes) -> bytes:
    # scrypt makes guessing the passphrase slow, even with many computers.
    return Scrypt(salt=salt, length=32, n=2**15, r=8, p=1).derive(phrase.encode())


def _nonce(prefix: bytes, counter: int, last: bool) -> bytes:
    # A fresh number for every piece; the last piece is marked, so a cut-off file is noticed.
    return prefix + struct.pack(">I", counter) + (b"\x01" if last else b"\x00")


def _write_atomically(target: Path, write) -> None:
    partial = target.with_name(target.name + ".partial")
    try:
        with open(partial, "wb") as out:
            write(out)
            out.flush()
            os.fsync(out.fileno())
        os.replace(partial, target)
    finally:
        if partial.exists():
            partial.unlink()


def lock_file(source, target, phrase: str | None = None) -> str:
    """
    Write a locked copy of `source` to `target`, then open it again to prove it is right.
    Returns the SHA-256 of the original. Nothing is left at `target` if anything fails.
    """
    source, target = Path(source), Path(target)
    phrase = phrase or passphrase()
    salt, prefix = os.urandom(_SALT), os.urandom(_PREFIX)
    header = MAGIC + salt + prefix
    aes = AESGCM(_key(phrase, salt))
    digest = hashlib.sha256()

    def write(out):
        out.write(header)
        with open(source, "rb") as src:
            counter, piece = 0, src.read(CHUNK)
            while True:
                after = src.read(CHUNK)
                last = not after
                digest.update(piece)
                sealed = aes.encrypt(_nonce(prefix, counter, last), piece, header)
                out.write(struct.pack(">I", len(sealed)) + sealed)
                if last:
                    return
                counter, piece = counter + 1, after

    target.parent.mkdir(parents=True, exist_ok=True)
    _write_atomically(target, write)
    try:
        if check_file(target, phrase) != digest.hexdigest():
            raise BackupLockError("The locked copy does not match the backup.")
    except Exception:
        target.unlink(missing_ok=True)
        raise
    return digest.hexdigest()


def _open_pieces(source: Path, phrase: str):
    with open(source, "rb") as src:
        header = src.read(_HEADER)
        if len(header) != _HEADER or not header.startswith(MAGIC):
            raise BackupLockError(f"{source.name} is not a locked Gym OS backup.")
        salt = header[len(MAGIC) : len(MAGIC) + _SALT]
        prefix = header[len(MAGIC) + _SALT :]
        aes = AESGCM(_key(phrase, salt))
        counter = 0
        while True:
            size = src.read(4)
            if len(size) != 4:
                raise BackupLockError(f"{source.name} is cut off: its last part is missing.")
            sealed = src.read(struct.unpack(">I", size)[0])
            piece = None
            for last in (False, True):
                try:
                    piece = aes.decrypt(_nonce(prefix, counter, last), sealed, header)
                except InvalidTag:
                    continue
                break
            if piece is None:
                raise BackupLockError(
                    f"{source.name} cannot be opened: wrong passphrase, or the file was changed."
                )
            yield piece
            if last:
                if src.read(1):
                    raise BackupLockError(f"{source.name} has extra data after its end.")
                return
            counter += 1


def check_file(source, phrase: str | None = None) -> str:
    """Open a locked copy without writing anything; returns the original's SHA-256."""
    digest = hashlib.sha256()
    for piece in _open_pieces(Path(source), phrase or passphrase()):
        digest.update(piece)
    return digest.hexdigest()


def unlock_file(source, target, phrase: str | None = None) -> str:
    """Write the original backup back out of a locked copy. Returns its SHA-256."""
    source, target = Path(source), Path(target)
    phrase = phrase or passphrase()
    digest = hashlib.sha256()

    def write(out):
        for piece in _open_pieces(source, phrase):
            digest.update(piece)
            out.write(piece)

    _write_atomically(target, write)
    return digest.hexdigest()


# --- Results of the backup scripts, and the email when one fails -----------------------

BACKUP = "backup"
COPY = "backup_copy"
STEPS = {"backup": BACKUP, "copy": COPY}
LATE_AFTER = timedelta(hours=26)

_WHAT = {BACKUP: "the nightly backup", COPY: "the copy of backups to the second place"}


def tell_the_team(subject: str, text: str) -> bool:
    """
    Email the platform's alert addresses (Platform > Alert emails). Only sent when a
    mailbox is set up in .env; otherwise the warning on the platform pages is all there is.
    """
    addresses = list(AlertAddress.objects.values_list("email", flat=True))
    if not addresses or not email_is_set_up():
        log.warning("Not emailed (no mailbox or no alert addresses): %s", subject)
        return False
    where = settings.PUBLIC_BASE_URL or "the Gym OS server"
    try:
        send_mail(
            f"Gym OS: {subject}",
            f"{text}\n\nServer: {where}\nSee Platform > Nightly job for the details.",
            settings.DEFAULT_FROM_EMAIL,
            addresses,
        )
    except Exception:
        log.exception("Could not send the backup alert email")
        return False
    return True


def record(step: str, *, ok: bool, summary: str) -> JobRun:
    """Written by the backup scripts after each run. A failure is emailed to the team."""
    name = STEPS[step]
    run = JobRun.objects.create(
        name=name, finished_at=timezone.now(), ok=ok, summary=(summary or "")[:4000]
    )
    if not ok:
        tell_the_team(f"{_WHAT[name]} FAILED", f"{_WHAT[name].capitalize()} failed.\n\n{summary}")
    return run


def runs(step: str, limit: int = 10):
    return JobRun.objects.filter(name=STEPS[step])[:limit]


def _last(name, **only):
    return JobRun.objects.filter(name=name, **only).order_by("-finished_at").first()


def warnings(now=None) -> list[str]:
    """What the platform pages say when backups need attention. Empty when all is well."""
    now = now or timezone.now()
    found = []
    for name, never in (
        (
            BACKUP,
            "No backup has been recorded on this server yet. "
            "Schedule scripts\\windows\\backup.ps1 every night.",
        ),
        (
            COPY,
            "Backups are only on this server: no locked copy in a second place yet "
            "(scripts\\windows\\copy-backup.ps1).",
        ),
    ):
        last, good = _last(name), _last(name, ok=True)
        if last is None:
            found.append(never)
        elif not last.ok:
            found.append(f"The last run of {_WHAT[name]} FAILED.")
        elif now - good.finished_at > LATE_AFTER:
            hours = int((now - good.finished_at).total_seconds() // 3600)
            found.append(f"{_WHAT[name].capitalize()} has not succeeded for {hours} hours.")
    return found


def nightly_check() -> str:
    """A step of the nightly job: email the team if a backup was missed without failing."""
    missed = [w for w in warnings() if "has not succeeded" in w]
    if missed:
        tell_the_team("a backup was missed", "\n".join(missed))
        return " ".join(missed) + " The team was told."
    return "Backups are up to date." if not warnings() else " ".join(warnings())
