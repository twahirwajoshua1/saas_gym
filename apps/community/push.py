"""
Notifications on phones (web push).

Push is on only when the three VAPID settings are present. If they are not, nothing
is attempted and the "Turn on notifications" button is hidden: nothing pretends.
A push carries no personal detail ("New message in Community"): the detail is seen
only after opening the app. A failure is logged and never breaks the action that
caused it.
"""

import json
import logging

from django.conf import settings
from django.db import transaction

from apps.community.models import Notification, Profile, PushSubscription
from apps.members.services import InvalidDetails

log = logging.getLogger(__name__)

TIMEOUT_SECONDS = 3

# What each kind of notification says on the lock screen. Never a name or a message.
GENERIC_TEXT = {
    "message": "New message in Community",
    "request": "New message request in Community",
    "crew_request": "You have an invitation to a crew",
    "crew_added": "You were added to a crew",
    "crew_message": "New messages in a crew",
    "meetup": "New meet-up in Community",
    "verified": "A coach verified your post",
    "witness": "A member asked you to witness a challenge",
    "moderation": "An update about your post",
}
DEFAULT_TEXT = "New activity in Community"


def is_configured() -> bool:
    return bool(settings.VAPID_PUBLIC_KEY and settings.VAPID_PRIVATE_KEY and settings.VAPID_SUBJECT)


def public_key() -> str:
    """The key the phone needs to subscribe, or an empty string when push is off."""
    return settings.VAPID_PUBLIC_KEY if is_configured() else ""


@transaction.atomic
def subscribe(profile: Profile, *, endpoint: str, p256dh: str, auth: str, open_url: str) -> None:
    if not is_configured():
        raise InvalidDetails("push", "off")
    endpoint = (endpoint or "").strip()
    if not endpoint.startswith("https://") or len(endpoint) > 2000 or not p256dh or not auth:
        raise InvalidDetails("push", "invalid")
    PushSubscription.objects.update_or_create(
        endpoint=endpoint,
        defaults={
            "profile": profile,
            "p256dh": p256dh[:200],
            "auth": auth[:100],
            "open_url": open_url[:200],
        },
    )


def unsubscribe(profile: Profile, endpoint: str) -> None:
    PushSubscription.objects.filter(profile=profile, endpoint=endpoint).delete()


def is_subscribed(profile: Profile) -> bool:
    return PushSubscription.objects.filter(profile=profile).exists()


def payload_for(notification: Notification, subscription: PushSubscription, count: int) -> dict:
    return {
        "title": "Community",
        "body": GENERIC_TEXT.get(notification.kind, DEFAULT_TEXT),
        "url": subscription.open_url,
        "count": count,
    }


def send_for(notification: Notification) -> int:
    """Push a notification to the recipient's phones. Returns how many were sent. Never raises."""
    if not is_configured():
        return 0
    sent = 0
    try:
        from pywebpush import WebPushException, webpush

        count = Notification.objects.filter(
            recipient=notification.recipient, read_at__isnull=True
        ).count()
        for sub in PushSubscription.objects.filter(profile=notification.recipient):
            try:
                webpush(
                    subscription_info={
                        "endpoint": sub.endpoint,
                        "keys": {"p256dh": sub.p256dh, "auth": sub.auth},
                    },
                    data=json.dumps(payload_for(notification, sub, count)),
                    vapid_private_key=settings.VAPID_PRIVATE_KEY,
                    vapid_claims={"sub": settings.VAPID_SUBJECT},
                    timeout=TIMEOUT_SECONDS,
                )
                sent += 1
            except WebPushException as problem:
                code = getattr(getattr(problem, "response", None), "status_code", None)
                if code in (404, 410):  # the phone no longer wants these
                    sub.delete()
                else:
                    log.warning("Push failed (%s) for subscription %s", code, sub.pk)
            except Exception:  # noqa: BLE001 - a push must never break the action
                log.exception("Push failed for subscription %s", sub.pk)
    except Exception:  # noqa: BLE001
        log.exception("Push could not be started")
    return sent
