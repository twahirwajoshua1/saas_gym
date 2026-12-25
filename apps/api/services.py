"""
Connections for other software: a read-only API, one key per program. Decision 0073.

- Only the owner makes or stops keys. A key is shown once; only its hash is kept.
- A key reads its own gym's data and nothing else (both tenant locks apply).
- Read only: nothing can be changed through it, so money records stay as they are.
"""

import hashlib
import secrets
from dataclasses import dataclass
from datetime import date

from django.db import connection, transaction
from django.utils import timezone

from apps.api.models import ApiKey
from apps.attendance.models import CheckIn
from apps.audit import services as audit
from apps.billing.models import Payment
from apps.core import tenant_db
from apps.gyms.models import StaffAssignment
from apps.gyms.permissions import OWNER_ONLY, require_role
from apps.members.models import Member, Membership
from apps.members.services import InvalidDetails

PAGE_LIMIT = 500


def _hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


@dataclass(frozen=True)
class NewKey:
    key: ApiKey
    secret: str  # shown once


@transaction.atomic
def make_key(*, by: StaffAssignment, name: str) -> NewKey:
    require_role(by, OWNER_ONLY)
    name = " ".join((name or "").split())[:80]
    if not name:
        raise InvalidDetails("name", "required")
    secret = "gymos_" + secrets.token_urlsafe(32)
    key = ApiKey.objects.create(
        gym=by.gym, name=name, prefix=secret[:12], key_hash=_hash(secret), created_by=by.person
    )
    audit.record(
        action="api.key_made",
        summary=f"A connection key was made for {name}",
        gym=by.gym,
        actor=by.person,
        target=key,
    )
    return NewKey(key, secret)


def stop_key(*, by: StaffAssignment, key: ApiKey) -> ApiKey:
    require_role(by, OWNER_ONLY)
    if key.gym_id != by.gym_id:
        raise InvalidDetails("key", "not_yours")
    if key.revoked_at is None:
        key.revoked_at = timezone.now()
        key.save(update_fields=["revoked_at"])
        audit.record(
            action="api.key_stopped",
            summary=f"The connection key for {key.name} was stopped",
            gym=by.gym,
            actor=by.person,
            target=key,
        )
    return key


def keys(gym):
    return ApiKey.objects.for_gym(gym)


def key_for(header: str) -> ApiKey | None:
    """The live key in an "Authorization: Bearer ..." header, with its gym set for the request."""
    if not header.startswith("Bearer "):
        return None
    secret = header[7:].strip()
    if not secret.startswith("gymos_") or len(secret) > 100:
        return None
    digest = _hash(secret)
    with connection.cursor() as cursor:
        cursor.execute("SELECT app_gym_for_api_key(%s)", [digest])
        gym_id = cursor.fetchone()[0]
    if gym_id is None:
        return None
    tenant_db.set_current_gym(gym_id)
    key = (
        ApiKey.objects.filter(gym_id=gym_id, key_hash=digest, revoked_at__isnull=True)
        .select_related("gym")
        .first()
    )
    if key is not None:
        ApiKey.objects.filter(pk=key.pk).update(last_used_at=timezone.now())
    return key


# --- What a key can read ------------------------------------------------------------


def _page(rows, offset: int):
    return list(rows[offset : offset + PAGE_LIMIT])


def members(gym, offset: int = 0) -> list[dict]:
    rows = Member.objects.for_gym(gym).select_related("person").order_by("id")
    return [
        {
            "id": str(m.public_id),
            "name": m.full_name,
            "phone": m.person.phone,
            "joined_on": timezone.localtime(m.created_at).date().isoformat(),
        }
        for m in _page(rows, offset)
    ]


def memberships(gym, offset: int = 0) -> list[dict]:
    rows = Membership.objects.for_gym(gym).select_related("member").order_by("id")
    return [
        {
            "member": str(m.member.public_id),
            "package": m.package_name,
            "starts_on": m.start_date.isoformat(),
            "ends_on": m.end_date.isoformat(),
            "cancelled": m.cancelled_at is not None,
        }
        for m in _page(rows, offset)
    ]


def payments(gym, start: date, end: date, offset: int = 0) -> list[dict]:
    rows = (
        Payment.objects.for_gym(gym)
        .filter(received_on__range=(start, end))
        .select_related("member")
        .order_by("number")
    )
    return [
        {
            "receipt": p.display_number,
            "member": str(p.member.public_id),
            "amount_rwf": p.amount_rwf,
            "method": p.method,
            "received_on": p.received_on.isoformat(),
            "reversed": p.is_reversed,
        }
        for p in _page(rows, offset)
    ]


def check_ins(gym, start: date, end: date, offset: int = 0) -> list[dict]:
    rows = (
        CheckIn.objects.for_gym(gym)
        .filter(checked_in_on__range=(start, end))
        .select_related("member", "branch")
        .order_by("id")
    )
    return [
        {
            "member": str(c.member.public_id),
            "at": c.checked_in_at.isoformat(),
            "branch": c.branch.name,
            "how": c.method,
        }
        for c in _page(rows, offset)
    ]
