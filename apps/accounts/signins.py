"""
The sign-in log: writing to it, and reading it for platform administrators.

Nothing here records a password. A line that cannot be written must never stop
someone signing in, so writing is guarded and failures are only logged.
"""

import ipaddress
import logging

from django.conf import settings
from django.db import transaction

from apps.accounts.models import SignInEvent

logger = logging.getLogger(__name__)

_LOOPBACK = {"127.0.0.1", "::1"}


def client_address(request) -> str | None:
    """
    The visitor's internet address.

    Behind Cloudflare's tunnel every request arrives from this machine, and
    Cloudflare puts the real address in the CF-Connecting-IP header. That
    header is believed only when the app is told it sits behind the tunnel
    AND the request really came from this machine, so a visitor cannot write
    their own.
    """
    if request is None:
        return None
    remote = request.META.get("REMOTE_ADDR", "")
    candidates = [remote]
    if settings.BEHIND_HTTPS_PROXY and remote in _LOOPBACK:
        candidates.insert(0, request.META.get("HTTP_CF_CONNECTING_IP", ""))
    for value in candidates:
        try:
            return str(ipaddress.ip_address(value.strip()))
        except ValueError:
            continue
    return None


def record(kind, *, identifier="", user=None, request=None, note="") -> None:
    """Add one line to the sign-in log."""
    try:
        name = ""
        if user is not None:
            identifier = identifier or user.username
            name = user.person.full_name[:120]
        device = ""
        if request is not None:
            device = request.META.get("HTTP_USER_AGENT", "")[:200]
        # A savepoint, so a failed write cannot spoil the surrounding work.
        with transaction.atomic():
            SignInEvent.objects.create(
                kind=kind,
                identifier=identifier[:254],
                user=user,
                name=name,
                ip_address=client_address(request),
                device=device,
                note=note[:200],
            )
    except Exception:  # noqa: BLE001 - the log must never block a sign-in
        logger.exception("Could not write to the sign-in log.")
