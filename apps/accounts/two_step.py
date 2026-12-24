"""
The platform administrator's second sign-in step (decision 0053, question 8).

After the password, platform staff who have set up an authenticator app
(Google Authenticator, Microsoft Authenticator, and the like) type the
6-digit code it shows. The codes follow the open standard (RFC 6238: 30
seconds, 6 digits, SHA-1), written out here in a few lines instead of adding a
package. Each code works once. Gym staff are not asked for one.
"""

import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote

from django.db import transaction
from django.utils import timezone

from apps.accounts import signins
from apps.accounts.models import SignInCode, SignInEvent, User

STEP_SECONDS = 30
DIGITS = 6
ISSUER = "Gym Business OS"


def new_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def code_for(secret: str, step: int) -> str:
    """The code an authenticator app shows for one 30-second step."""
    padded = secret + "=" * (-len(secret) % 8)
    key = base64.b32decode(padded, casefold=True)
    digest = hmac.new(key, struct.pack(">Q", step), hashlib.sha1).digest()
    start = digest[-1] & 0x0F
    number = struct.unpack(">I", digest[start : start + 4])[0] & 0x7FFFFFFF
    return str(number % 10**DIGITS).zfill(DIGITS)


def current_step(now: float | None = None) -> int:
    return int((now if now is not None else time.time()) // STEP_SECONDS)


def _matching_step(secret: str, code: str, now: float | None = None) -> int | None:
    """The step the code belongs to, allowing one step either side for a slow phone clock."""
    code = "".join(ch for ch in (code or "") if ch.isdigit())
    if len(code) != DIGITS:
        return None
    here = current_step(now)
    for step in (here - 1, here, here + 1):
        if hmac.compare_digest(code_for(secret, step), code):
            return step
    return None


def is_on(user) -> bool:
    """Does this account need a code after the password? Only platform staff who set one up."""
    if not (user and user.is_staff):
        return False
    return SignInCode.objects.filter(user=user, confirmed_at__isnull=False).exists()


def setup_link(user: User, secret: str) -> str:
    """The otpauth:// address an authenticator app reads from the QR code."""
    label = quote(f"{ISSUER}:{user.username}")
    return (
        f"otpauth://totp/{label}?secret={secret}&issuer={quote(ISSUER)}"
        f"&digits={DIGITS}&period={STEP_SECONDS}"
    )


@transaction.atomic
def start_setup(user: User) -> SignInCode:
    """
    The account's secret: a new one the first time, the same one on every later
    visit (the phone scanned it), unused until confirmed with a first code.
    """
    existing = SignInCode.objects.filter(user=user).first()
    if existing:
        return existing
    return SignInCode.objects.create(user=user, secret=new_secret())


@transaction.atomic
def confirm_setup(user: User, code: str, now: float | None = None) -> bool:
    row = SignInCode.objects.select_for_update().filter(user=user).first()
    if row is None or row.confirmed_at:
        return False
    step = _matching_step(row.secret, code, now)
    if step is None:
        return False
    row.confirmed_at = timezone.now()
    row.last_step = step
    row.save(update_fields=["confirmed_at", "last_step"])
    signins.record(SignInEvent.Kind.CODE_SET, user=user)
    return True


@transaction.atomic
def check(user: User, code: str, now: float | None = None) -> bool:
    """The code typed at sign-in. Each code is accepted once."""
    row = (
        SignInCode.objects.select_for_update().filter(user=user, confirmed_at__isnull=False).first()
    )
    if row is None:
        return False
    step = _matching_step(row.secret, code, now)
    if step is None or step <= row.last_step:
        signins.record(SignInEvent.Kind.CODE_WRONG, user=user)
        return False
    row.last_step = step
    row.save(update_fields=["last_step"])
    return True


@transaction.atomic
def remove(user: User, note: str = "") -> bool:
    """Take the authenticator off an account (a lost phone). Logged."""
    removed, _ = SignInCode.objects.filter(user=user).delete()
    if removed:
        signins.record(SignInEvent.Kind.CODE_REMOVED, user=user, note=note[:200])
    return bool(removed)
