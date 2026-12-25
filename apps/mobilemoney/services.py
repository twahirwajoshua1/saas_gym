"""
Rules for paying a gym by mobile money from the member's phone. Decision 0062.

- The owner connects the gym's own merchant account and tests it. Members see
  "Pay now" only for a connection that passed its test and is switched on.
- A member asks to pay one bill; their phone shows the provider's prompt and
  they type their PIN there. We never see or hold the money.
- We only believe the provider's own answer to "was it paid?", asked by us.
  A message arriving at our callback address only makes us ask.
- When it is paid, the payment and its receipt are recorded exactly once.
"""

from django.conf import settings
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from apps.audit import services as audit
from apps.billing import services as billing
from apps.billing.models import Invoice, PaymentMethod
from apps.gyms.models import Gym, StaffAssignment
from apps.gyms.permissions import OWNER_ONLY, require_role
from apps.members.models import Member
from apps.members.services import InvalidDetails
from apps.mobilemoney import providers, secrets
from apps.mobilemoney.models import Connection, PayRequest, Provider, RequestStatus
from apps.people.phones import InvalidPhoneNumber, normalize_phone

METHOD_FOR = {Provider.MTN: PaymentMethod.MTN_MOMO, Provider.AIRTEL: PaymentMethod.AIRTEL_MONEY}
CHECK_EVERY_SECONDS = 4
MOBILE_PREFIXES = {Provider.MTN: ("78", "79"), Provider.AIRTEL: ("72", "73")}


def connections(gym: Gym) -> dict[str, Connection]:
    return {c.provider: c for c in Connection.objects.for_gym(gym)}


def ready_providers(gym: Gym) -> list[str]:
    """Which providers members may pay with from their phone, today."""
    return [c.provider for c in Connection.objects.for_gym(gym) if c.ready]


def keys_for(connection: Connection) -> providers.Keys:
    return providers.Keys(
        base_url=connection.base_url,
        username=connection.username,
        secret=secrets.unlock(connection.secret_encrypted),
        subscription_key=secrets.unlock(connection.subscription_key_encrypted),
        target_environment=connection.target_environment,
    )


# --- The owner connects the gym's account ------------------------------------------


@transaction.atomic
def save_connection(
    *,
    by: StaffAssignment,
    provider: str,
    base_url: str,
    username: str,
    secret: str,
    subscription_key: str = "",
    target_environment: str = "",
    is_live: bool = False,
) -> Connection:
    """
    Save the keys for the gym's own account, then test them with the provider.
    A blank secret keeps the one saved before. Saving switches members' button
    off until the new keys have passed their test.
    """
    require_role(by, OWNER_ONLY)
    if provider not in Provider.values:
        raise InvalidDetails("provider", "invalid")
    base_url = (base_url or "").strip()
    if not base_url.startswith("https://"):
        raise InvalidDetails("base_url", "invalid")
    username = (username or "").strip()
    if not username:
        raise InvalidDetails("username", "required")
    target_environment = (target_environment or "").strip()
    if provider == Provider.MTN and not target_environment:
        raise InvalidDetails("target_environment", "required")

    connection = Connection.objects.for_gym(by.gym).filter(provider=provider).first()
    if connection is None:
        connection = Connection(gym=by.gym, provider=provider)
    if secret.strip():
        connection.secret_encrypted = secrets.lock(secret.strip())
    if subscription_key.strip():
        connection.subscription_key_encrypted = secrets.lock(subscription_key.strip())
    if not connection.secret_encrypted:
        raise InvalidDetails("secret", "required")
    if provider == Provider.MTN and not connection.subscription_key_encrypted:
        raise InvalidDetails("subscription_key", "required")
    connection.base_url = base_url
    connection.username = username
    connection.target_environment = target_environment
    connection.is_live = bool(is_live)
    connection.tested_ok_at = None
    connection.is_on = False
    connection.save()
    audit.record(
        action="mobile_money.keys_saved",
        summary=f"{connection.get_provider_display()} keys were saved",
        gym=by.gym,
        actor=by.person,
        target=connection,
        details={"live": connection.is_live},
    )
    return test_connection(by=by, connection=connection)


def test_connection(*, by: StaffAssignment, connection: Connection) -> Connection:
    """Ask the provider for a token with the saved keys. Records the result."""
    require_role(by, OWNER_ONLY)
    try:
        providers.test_keys(connection.provider, keys_for(connection))
    except providers.ProviderError as problem:
        connection.tested_ok_at, connection.last_error = None, str(problem)[:300]
        connection.is_on = False
    else:
        connection.tested_ok_at, connection.last_error = timezone.now(), ""
    connection.save(update_fields=["tested_ok_at", "last_error", "is_on", "updated_at"])
    return connection


def switch(*, by: StaffAssignment, connection: Connection, on: bool) -> Connection:
    require_role(by, OWNER_ONLY)
    if on and connection.tested_ok_at is None:
        raise InvalidDetails("is_on", "not_tested")
    connection.is_on = on
    connection.save(update_fields=["is_on", "updated_at"])
    audit.record(
        action="mobile_money.switched_on" if on else "mobile_money.switched_off",
        summary=f"Paying by {connection.get_provider_display()} from the phone was switched "
        + ("on" if on else "off"),
        gym=by.gym,
        actor=by.person,
        target=connection,
    )
    return connection


# --- A member pays ----------------------------------------------------------------


def guess_provider(phone: str) -> str | None:
    """+25078/79 is MTN, +25072/73 is Airtel."""
    digits = phone.lstrip("+")
    for provider, prefixes in MOBILE_PREFIXES.items():
        if digits.startswith("250") and digits[3:5] in prefixes:
            return provider
    return None


def _callback_url(gym: Gym, pay_request: PayRequest) -> str:
    base = getattr(settings, "PUBLIC_BASE_URL", "").rstrip("/")
    if not base.startswith("https://"):
        return ""
    path = reverse("mobilemoney:callback", args=[gym.public_id, pay_request.public_id])
    return base + path


def ask_member_to_pay(*, member: Member, invoice: Invoice, phone: str) -> PayRequest:
    """
    Send the provider's prompt to the member's phone for what is still owed on
    one bill. Raises InvalidDetails if that cannot be done.
    """
    gym = member.gym
    if invoice.gym_id != gym.id or invoice.member_id != member.id:
        raise InvalidDetails("invoice", "invalid")
    try:
        phone = normalize_phone(phone or member.person.phone)
    except InvalidPhoneNumber:
        raise InvalidDetails("phone", "invalid") from None
    provider = guess_provider(phone)
    connection = connections(gym).get(provider)
    if provider is None or connection is None or not connection.ready:
        raise InvalidDetails("phone", "provider_not_connected")
    owed = billing.outstanding_on(invoice)
    if owed <= 0:
        raise InvalidDetails("invoice", "nothing_owed")
    if (
        PayRequest.objects.for_gym(gym)
        .filter(invoice=invoice, status=RequestStatus.WAITING)
        .exists()
    ):
        raise InvalidDetails("invoice", "already_waiting")

    pay_request = PayRequest.objects.create(
        gym=gym, provider=provider, member=member, invoice=invoice, amount_rwf=owed, phone=phone
    )
    try:
        providers.request_to_pay(
            provider,
            keys_for(connection),
            reference=str(pay_request.public_id),
            phone=phone,
            amount=owed,
            note=f"{gym.name} {invoice.display_number}",
            callback=_callback_url(gym, pay_request),
        )
    except providers.ProviderError as problem:
        _finish(pay_request, RequestStatus.FAILED, reason=str(problem))
        raise InvalidDetails("phone", "provider_refused") from None
    return pay_request


def _finish(pay_request: PayRequest, status: str, *, reference: str = "", reason: str = ""):
    pay_request.status = status
    pay_request.provider_reference = reference[:80]
    pay_request.reason = reason[:200]
    pay_request.finished_at = timezone.now()
    pay_request.save(
        update_fields=["status", "provider_reference", "reason", "finished_at", "payment"]
    )


def check(pay_request: PayRequest, *, force: bool = False) -> PayRequest:
    """
    Ask the provider whether this request was paid, and record the payment if
    so. Safe to call any number of times: the payment is recorded once.
    """
    if pay_request.status != RequestStatus.WAITING:
        return pay_request
    now = timezone.now()
    if (
        not force
        and pay_request.checked_at
        and (now - pay_request.checked_at).total_seconds() < CHECK_EVERY_SECONDS
    ):
        return pay_request
    connection = connections(pay_request.gym).get(pay_request.provider)
    if connection is None:
        return pay_request
    PayRequest.objects.filter(pk=pay_request.pk).update(checked_at=now)
    try:
        answer = providers.status_of(
            pay_request.provider, keys_for(connection), reference=str(pay_request.public_id)
        )
    except providers.ProviderError:
        return pay_request  # Asked again on the next look; nothing is decided on no answer.
    if answer.status == providers.WAITING:
        return pay_request
    if answer.status == providers.FAILED:
        with transaction.atomic():
            locked = PayRequest.objects.select_for_update().get(pk=pay_request.pk)
            if locked.status == RequestStatus.WAITING:
                _finish(locked, RequestStatus.FAILED, reason=answer.reason)
        return PayRequest.objects.get(pk=pay_request.pk)
    return _record_paid(pay_request, answer)


@transaction.atomic
def _record_paid(pay_request: PayRequest, answer: providers.Answer) -> PayRequest:
    locked = PayRequest.objects.select_for_update().get(pk=pay_request.pk)
    if locked.status != RequestStatus.WAITING:
        return locked
    invoice = Invoice.objects.for_gym(locked.gym).get(pk=locked.invoice_id)
    if billing.outstanding_on(invoice) < locked.amount_rwf:
        # The bill was paid some other way while the member was paying: the
        # money is in the gym's account, and a person decides what to do.
        _finish(
            locked,
            RequestStatus.CHECK_AT_DESK,
            reference=answer.provider_reference,
            reason="Paid, but the bill was already paid another way.",
        )
        return locked
    payment = billing.record_provider_payment(
        invoice=invoice,
        amount_rwf=locked.amount_rwf,
        method=METHOD_FOR[locked.provider],
        reference=answer.provider_reference,
        idempotency_key=locked.public_id,
    )
    locked.payment = payment
    _finish(locked, RequestStatus.PAID, reference=answer.provider_reference)
    return locked


def waiting_for(member: Member):
    return PayRequest.objects.for_gym(member.gym).filter(
        member=member, status=RequestStatus.WAITING
    )


def recent(gym: Gym, limit: int = 30):
    return PayRequest.objects.for_gym(gym).select_related("member__person", "invoice")[:limit]
