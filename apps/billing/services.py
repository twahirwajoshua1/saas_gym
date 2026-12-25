"""
Business rules for money: selling a membership, recording and reversing payments.

Every function that changes something takes `by` (the staff assignment of the
person doing it), checks their role and that the gym has the Payments and
Finance application, and does all of its work in one database transaction:
either everything is saved, including the ledger and audit lines, or nothing is.
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count, Sum
from django.utils import timezone

from apps.audit import services as audit
from apps.billing.models import (
    Allocation,
    EbmNumber,
    Invoice,
    InvoiceCancellation,
    InvoiceLine,
    LedgerEntry,
    LedgerKind,
    Payment,
    PaymentMethod,
    Reversal,
    Sequence,
    ShiftClose,
)
from apps.core import messaging
from apps.gyms.models import Gym, StaffAssignment
from apps.gyms.permissions import FRONT_DESK_ROLES, OWNER_ONLY, require_role
from apps.members import portal as member_portal
from apps.members import services as member_services
from apps.members.models import (
    DurationUnit,
    Member,
    Membership,
    Package,
    Service,
    Ticketbook,
)
from apps.members.services import InvalidDetails
from apps.modules import services as module_services
from apps.modules.catalog import PAYMENTS_FINANCE
from apps.shop import services as shop

MOBILE_MONEY = (PaymentMethod.MTN_MOMO, PaymentMethod.AIRTEL_MONEY)


class AlreadyReversed(Exception):
    """This payment has already been reversed."""


@dataclass(frozen=True)
class PaymentInput:
    """A payment as typed in. `amount_rwf=None` means "the full amount owed"."""

    method: str
    amount_rwf: int | None = None
    reference: str = ""


@dataclass(frozen=True)
class Sale:
    """
    One package sold. A package for a length of time gives a membership; a
    package counted in visits gives a ticketbook. Exactly one of the two is set.
    """

    invoice: Invoice
    payment: Payment | None
    membership: Membership | None = None
    ticketbook: Ticketbook | None = None

    @property
    def package_name(self) -> str:
        return (self.membership or self.ticketbook).package_name


# --- Shared checks ----------------------------------------------------------


def payments_enabled(gym: Gym) -> bool:
    return module_services.is_enabled(gym, PAYMENTS_FINANCE)


def _require_payments(gym: Gym) -> None:
    if not payments_enabled(gym):
        raise PermissionDenied("Payments and Finance is not switched on for this gym.")


def _same_gym(by: StaffAssignment, record) -> None:
    if record.gym_id != by.gym_id:
        raise PermissionDenied("That record belongs to a different gym.")


def _lock_and_next_number(gym: Gym, name: str) -> int:
    """
    Take the gym's next invoice or receipt number.

    The row is locked until the transaction ends, so two people saving at the
    same moment wait for each other and can never get the same number.
    """
    sequence, _ = Sequence.objects.select_for_update().get_or_create(gym=gym, name=name)
    sequence.last_number += 1
    sequence.save(update_fields=["last_number"])
    return sequence.last_number


def _lock_billing(gym: Gym) -> None:
    """Make money changes for one gym happen one at a time."""
    Sequence.objects.select_for_update().get_or_create(gym=gym, name="lock")


# --- Reading ----------------------------------------------------------------


def paid_towards(invoice: Invoice) -> int:
    """How much has been paid towards an invoice, leaving out reversed payments."""
    total = Allocation.objects.for_gym(invoice.gym).filter(
        invoice=invoice, payment__reversal__isnull=True
    )
    return total.aggregate(sum=Sum("amount_rwf"))["sum"] or 0


def outstanding_on(invoice: Invoice) -> int:
    """How much is still owed on an invoice."""
    return invoice.total_rwf - paid_towards(invoice)


def member_balance(member: Member) -> int:
    """What the member owes the gym in total, from the ledger."""
    entries = LedgerEntry.objects.for_gym(member.gym).filter(member=member)
    return entries.aggregate(sum=Sum("amount_rwf"))["sum"] or 0


def _with_owed(invoices) -> list[Invoice]:
    """
    Turn invoices into a list, each with `owed_rwf` (total minus what was paid).

    A cancelled invoice owes nothing: it is kept on record, but it no longer
    counts as a debt.
    """
    result = list(invoices)
    for invoice in result:
        invoice.owed_rwf = 0 if invoice.is_cancelled else invoice.total_rwf - invoice.paid_rwf
    return result


def invoices_for(member: Member) -> list[Invoice]:
    """A member's invoices, newest first, each with `paid_rwf` and `owed_rwf`."""
    invoices = Invoice.objects.for_gym(member.gym).filter(member=member)
    return _with_owed(invoices.with_paid().select_related("cancellation").prefetch_related("lines"))


def payments_for(member: Member):
    return Payment.objects.for_gym(member.gym).filter(member=member).select_related("reversal")


def recent_payments(gym: Gym, limit: int = 25):
    return Payment.objects.for_gym(gym).select_related("member", "reversal")[:limit]


def collected_on(gym: Gym, day: date) -> int:
    """Money received on a day, leaving out reversed payments."""
    payments = Payment.objects.for_gym(gym).filter(received_on=day, reversal__isnull=True)
    return payments.aggregate(sum=Sum("amount_rwf"))["sum"] or 0


def unpaid_invoices(gym: Gym):
    """Invoices with something still owed, oldest first, as a list."""
    invoices = (
        Invoice.objects.for_gym(gym)
        .with_paid()
        .select_related("member", "cancellation")
        .order_by("number")
    )
    return [invoice for invoice in _with_owed(invoices) if invoice.owed_rwf > 0]


def total_outstanding(gym: Gym) -> int:
    """Everything members owe the gym, from the ledger."""
    return LedgerEntry.objects.for_gym(gym).aggregate(sum=Sum("amount_rwf"))["sum"] or 0


# --- Changing ---------------------------------------------------------------


def _create_payment(
    *, by: StaffAssignment, invoice: Invoice, payment: PaymentInput, idempotency_key
) -> Payment:
    """Validate and save a payment towards an invoice. The caller holds the lock."""
    return _save_payment(
        gym=by.gym,
        person=by.person,
        invoice=invoice,
        payment=payment,
        idempotency_key=idempotency_key,
    )


def _save_payment(*, gym, person, invoice: Invoice, payment: PaymentInput, idempotency_key):
    """Save a payment; `person` is who received it, or None when the provider confirmed it."""
    if payment.method not in PaymentMethod.values:
        raise InvalidDetails("method", "invalid")

    owed = outstanding_on(invoice)
    amount = owed if payment.amount_rwf is None else payment.amount_rwf
    if not isinstance(amount, int) or isinstance(amount, bool) or amount <= 0:
        raise InvalidDetails("amount_rwf", "out_of_range")
    if amount > owed:
        raise InvalidDetails("amount_rwf", "more_than_owed")

    # The transaction reference is no longer typed in at the desk: the number is
    # long, nobody reads it off a phone correctly, and a wrong one is worse than
    # none. A provider fills it in when mobile money is connected (decision 0062).
    reference = " ".join((payment.reference or "").split())[:60]

    saved = Payment.objects.create(
        gym=gym,
        number=_lock_and_next_number(gym, "receipt"),
        member=invoice.member,
        amount_rwf=amount,
        method=payment.method,
        reference=reference,
        received_by=person,
        idempotency_key=idempotency_key,
    )
    Allocation.objects.create(gym=gym, payment=saved, invoice=invoice, amount_rwf=amount)
    LedgerEntry.objects.create(
        gym=gym,
        member=invoice.member,
        kind=LedgerKind.PAYMENT_RECEIVED,
        amount_rwf=-amount,
        invoice=invoice,
        payment=saved,
        created_by=person,
    )
    audit.record(
        action="payment.recorded",
        summary=(
            f"{amount:,} RWF received from {invoice.member.full_name} "
            f"by {saved.get_method_display()} ({saved.display_number})"
        ),
        gym=gym,
        actor=person,
        target=saved,
        details={"invoice": invoice.display_number, "amount_rwf": amount, "method": saved.method},
    )
    _earn_invite_reward_if_a_full_month_is_paid(invoice)
    return saved


@transaction.atomic
def record_provider_payment(
    *, invoice: Invoice, amount_rwf: int, method: str, reference: str, idempotency_key
) -> Payment:
    """
    Record money that MTN or Airtel confirmed was paid into the gym's own
    account (decision 0062). Nobody at the desk received it, so it has no
    receiver. The same key twice returns the first payment.
    """
    gym = invoice.gym
    _require_payments(gym)
    _lock_billing(gym)
    earlier = Payment.objects.for_gym(gym).filter(idempotency_key=idempotency_key).first()
    if earlier is not None:
        return earlier
    return _save_payment(
        gym=gym,
        person=None,
        invoice=invoice,
        payment=PaymentInput(method=method, amount_rwf=amount_rwf, reference=reference),
        idempotency_key=idempotency_key,
    )


def _months_of(membership) -> int:
    """How many whole months a membership covers (0 if it is not counted in months)."""
    if membership.duration_unit == DurationUnit.MONTH:
        return membership.duration_count
    if membership.duration_unit == DurationUnit.YEAR:
        return membership.duration_count * 12
    return 0


def _discounts(member, membership, *, was_new_joiner, day=None):
    """
    What takes money off this sale. A running promotion and the member's
    reward add up (question 20, decided 2026-12-24): the promotion comes off
    the list price first, then the reward's percentage comes off what is left.
    Returns (promo or None, promo_off, reward or None, reward_off).
    """
    promo = member_services.promotion_for(
        member.gym, membership.package, day=day, new_joiner=was_new_joiner
    )
    promo_off = promo.discount_rwf if promo.promotion is not None else 0
    reward, reward_off = _reward_on_sale(member, membership, membership.price_rwf - promo_off)
    return (promo if promo_off else None), promo_off, reward, reward_off


def _reward_on_sale(member: Member, membership, price_rwf: int):
    """The reward this sale will use, and what it takes off `price_rwf`. (None, 0) if none."""
    months = _months_of(membership)
    reward = member_portal.best_unused_reward(member) if months else None
    discount = member_portal.discount_for(reward, price_rwf=price_rwf, months=months)
    if discount <= 0:
        return None, 0
    return reward, discount


def _spend_reward(*, by, reward, invoice, discount: int) -> None:
    reward.used_on = timezone.localdate()
    reward.used_invoice_id = invoice.pk
    reward.discount_rwf = discount
    reward.save(update_fields=["used_on", "used_invoice_id", "discount_rwf"])
    audit.record(
        action="reward.used",
        summary=(
            f"{reward.get_kind_display()}: {reward.percent}% off one month "
            f"({discount:,} RWF) used by {invoice.member.full_name} on {invoice.display_number}"
        ),
        gym=by.gym,
        actor=by.person,
        target=reward,
    )


def _earn_invite_reward_if_a_full_month_is_paid(invoice: Invoice) -> None:
    """A friend paid in full for a month or more: the member who invited them earns the reward."""
    if outstanding_on(invoice) > 0:
        return
    for line in invoice.lines.select_related("membership"):
        if line.membership_id and _months_of(line.membership) >= 1:
            member_portal.earn_invite_reward(invited=invoice.member)
            return


@transaction.atomic
def sell_membership(
    *,
    by: StaffAssignment,
    member: Member,
    package: Package,
    start_date: date,
    idempotency_key,
    payment: PaymentInput | None = None,
    promotion_day: date | None = None,
) -> Sale:
    """
    Sell a package to a member: create the membership and its invoice, and
    record a payment if one is given (`payment=None` means "pay later").

    A promotion running today (or on `promotion_day`, for somebody who signed
    up on their phone while it was on) takes money off, unless a reward would
    take off more.

    If the same form arrives twice, the first sale is returned and nothing new
    is recorded. Raises InvalidDetails for wrong values.
    """
    require_role(by, FRONT_DESK_ROLES)
    _require_payments(by.gym)
    _same_gym(by, member)
    _same_gym(by, package)
    _lock_billing(by.gym)

    earlier = Invoice.objects.for_gym(by.gym).filter(idempotency_key=idempotency_key).first()
    if earlier is not None:
        line = earlier.lines.select_related("membership").first()
        first_payment = (
            Payment.objects.for_gym(by.gym).filter(idempotency_key=idempotency_key).first()
        )
        return Sale(membership=line.membership, invoice=earlier, payment=first_payment)

    member_services.apply_due_price_changes(by.gym)
    package.refresh_from_db(fields=["price_rwf"])
    was_new_joiner = member_services.is_new_joiner(member)
    membership = member_services.create_membership(
        by=by, member=member, package=package, start_date=start_date
    )
    promo, promo_off, reward, reward_off = _discounts(
        member, membership, was_new_joiner=was_new_joiner, day=promotion_day
    )
    charged = membership.price_rwf - promo_off - reward_off
    invoice = Invoice.objects.create(
        gym=by.gym,
        number=_lock_and_next_number(by.gym, "invoice"),
        member=member,
        total_rwf=charged,
        idempotency_key=idempotency_key,
        created_by=by.person,
    )
    InvoiceLine.objects.create(
        gym=by.gym,
        invoice=invoice,
        description=(
            f"{membership.package_name}, {membership.start_date:%d %b %Y} "
            f"to {membership.end_date:%d %b %Y}"
            + (
                f" ({promo.promotion.value_label}: {promo.promotion.name}, {promo_off:,} RWF off)"
                if promo
                else ""
            )
            + (f" ({reward.percent}% reward, {reward_off:,} RWF off)" if reward else "")
        ),
        amount_rwf=charged,
        membership=membership,
        promotion=promo.promotion if promo else None,
        promotion_discount_rwf=promo_off,
    )
    if reward is not None:
        _spend_reward(by=by, reward=reward, invoice=invoice, discount=reward_off)
    LedgerEntry.objects.create(
        gym=by.gym,
        member=member,
        kind=LedgerKind.INVOICE_ISSUED,
        amount_rwf=invoice.total_rwf,
        invoice=invoice,
        created_by=by.person,
    )
    audit.record(
        action="invoice.issued",
        summary=(
            f"{invoice.display_number} for {invoice.total_rwf:,} RWF issued to {member.full_name}"
        ),
        gym=by.gym,
        actor=by.person,
        target=invoice,
        details={"membership": membership.public_id, "total_rwf": invoice.total_rwf},
    )

    saved_payment = None
    if payment is not None:
        saved_payment = _create_payment(
            by=by, invoice=invoice, payment=payment, idempotency_key=idempotency_key
        )
    return Sale(membership=membership, invoice=invoice, payment=saved_payment)


@transaction.atomic
def cancel_sale(*, by: StaffAssignment, membership: Membership, reason: str) -> Membership:
    """
    Cancel a membership that was sold wrongly, or stop one for a member being
    refused service. Front-desk roles.

    Once a receipt has printed, a sale cannot be edited or refunded; this is
    the only way to undo it. It takes the membership's invoice down with it,
    by the same reason, so the member no longer owes for it. Nothing is
    deleted: the invoice stays exactly as issued, marked cancelled, and any
    money already paid stays paid (it is not handed back).
    """
    require_role(by, FRONT_DESK_ROLES)
    _same_gym(by, membership)
    _lock_billing(by.gym)

    reason = " ".join((reason or "").split())[:300]
    membership = member_services.cancel_membership(by=by, membership=membership, reason=reason)

    line = (
        InvoiceLine.objects.for_gym(by.gym)
        .filter(membership=membership)
        .select_related("invoice")
        .first()
    )
    if line is None or line.invoice.is_cancelled:
        return membership

    invoice = line.invoice
    InvoiceCancellation.objects.create(
        gym=by.gym, invoice=invoice, reason=reason, cancelled_by=by.person
    )
    # Only what is still unpaid is taken off what the member owes. Money
    # already paid stays paid: cancelling does not refund it (see cancel_sale's
    # docstring), so the ledger must not be reversed twice for the same cash.
    still_owed = outstanding_on(invoice)
    if still_owed:
        LedgerEntry.objects.create(
            gym=by.gym,
            member=invoice.member,
            kind=LedgerKind.INVOICE_CANCELLED,
            amount_rwf=-still_owed,
            invoice=invoice,
            created_by=by.person,
        )
    audit.record(
        action="invoice.cancelled",
        summary=f"{invoice.display_number} for {invoice.member.full_name} was cancelled: {reason}",
        gym=by.gym,
        actor=by.person,
        target=invoice,
    )
    return membership


@transaction.atomic
def sell_ticketbook(
    *,
    by: StaffAssignment,
    member: Member,
    package: Package,
    idempotency_key,
    payment: PaymentInput | None = None,
    promotion_day: date | None = None,
) -> Sale:
    """
    Sell a package counted in visits, for example 15 swimming tickets: create
    the ticketbook and its invoice, and record a payment if one is given.

    If the same form arrives twice, the first sale is returned and nothing new
    is recorded.
    """
    require_role(by, FRONT_DESK_ROLES)
    _require_payments(by.gym)
    _same_gym(by, member)
    _same_gym(by, package)
    _lock_billing(by.gym)

    earlier = Invoice.objects.for_gym(by.gym).filter(idempotency_key=idempotency_key).first()
    if earlier is not None:
        line = earlier.lines.select_related("ticketbook").first()
        first_payment = (
            Payment.objects.for_gym(by.gym).filter(idempotency_key=idempotency_key).first()
        )
        return Sale(ticketbook=line.ticketbook, invoice=earlier, payment=first_payment)

    member_services.apply_due_price_changes(by.gym)
    package.refresh_from_db(fields=["price_rwf"])
    was_new_joiner = member_services.is_new_joiner(member)
    book = member_services.create_ticketbook(by=by, member=member, package=package)
    promo = member_services.promotion_for(
        by.gym, package, day=promotion_day, new_joiner=was_new_joiner
    )
    charged = book.price_rwf - promo.discount_rwf
    invoice = Invoice.objects.create(
        gym=by.gym,
        number=_lock_and_next_number(by.gym, "invoice"),
        member=member,
        total_rwf=charged,
        idempotency_key=idempotency_key,
        created_by=by.person,
    )
    InvoiceLine.objects.create(
        gym=by.gym,
        invoice=invoice,
        description=(
            f"{book.package_name}: {book.visits_allowed} visits, {book.expiry_label}"
            + (
                f" ({promo.promotion.value_label}: {promo.promotion.name}, "
                f"{promo.discount_rwf:,} RWF off)"
                if promo.promotion
                else ""
            )
        ),
        amount_rwf=charged,
        ticketbook=book,
        promotion=promo.promotion,
        promotion_discount_rwf=promo.discount_rwf,
    )
    LedgerEntry.objects.create(
        gym=by.gym,
        member=member,
        kind=LedgerKind.INVOICE_ISSUED,
        amount_rwf=invoice.total_rwf,
        invoice=invoice,
        created_by=by.person,
    )
    audit.record(
        action="invoice.issued",
        summary=(
            f"{invoice.display_number} for {invoice.total_rwf:,} RWF issued to {member.full_name}"
        ),
        gym=by.gym,
        actor=by.person,
        target=invoice,
        details={"ticketbook": book.public_id, "total_rwf": invoice.total_rwf},
    )

    saved_payment = None
    if payment is not None:
        saved_payment = _create_payment(
            by=by, invoice=invoice, payment=payment, idempotency_key=idempotency_key
        )
    return Sale(ticketbook=book, invoice=invoice, payment=saved_payment)


def sell_package(
    *,
    by: StaffAssignment,
    member: Member,
    package: Package,
    start_date: date,
    idempotency_key,
    payment: PaymentInput | None = None,
    promotion_day: date | None = None,
) -> Sale:
    """
    Sell any package. Which kind it is decides what the member gets: a
    membership for a length of time, or a book of prepaid visits.
    """
    if package.is_count:
        return sell_ticketbook(
            by=by,
            member=member,
            package=package,
            idempotency_key=idempotency_key,
            payment=payment,
            promotion_day=promotion_day,
        )
    return sell_membership(
        by=by,
        member=member,
        package=package,
        start_date=start_date,
        idempotency_key=idempotency_key,
        payment=payment,
        promotion_day=promotion_day,
    )


@dataclass(frozen=True)
class SessionSale:
    invoice: Invoice
    payment: Payment | None


MAX_SESSIONS_PER_SALE = 50


@transaction.atomic
def sell_sessions(
    *,
    by: StaffAssignment,
    member: Member,
    service: Service,
    quantity: int,
    idempotency_key,
    payment: PaymentInput | None = None,
) -> SessionSale:
    """
    Sell single sessions of a service (for example 2 x Sauna) to a member, with
    an invoice, and a payment if one is given. No membership is needed.
    """
    require_role(by, FRONT_DESK_ROLES)
    _require_payments(by.gym)
    _same_gym(by, member)
    _same_gym(by, service)
    _lock_billing(by.gym)

    earlier = Invoice.objects.for_gym(by.gym).filter(idempotency_key=idempotency_key).first()
    if earlier is not None:
        first_payment = (
            Payment.objects.for_gym(by.gym).filter(idempotency_key=idempotency_key).first()
        )
        return SessionSale(invoice=earlier, payment=first_payment)

    if not service.is_active:
        raise InvalidDetails("service", "archived")
    if not isinstance(quantity, int) or not 0 < quantity <= MAX_SESSIONS_PER_SALE:
        raise InvalidDetails("quantity", "out_of_range")

    total = service.price_rwf * quantity
    invoice = Invoice.objects.create(
        gym=by.gym,
        number=_lock_and_next_number(by.gym, "invoice"),
        member=member,
        total_rwf=total,
        idempotency_key=idempotency_key,
        created_by=by.person,
    )
    description = service.name if quantity == 1 else f"{service.name} x {quantity}"
    InvoiceLine.objects.create(
        gym=by.gym,
        invoice=invoice,
        description=f"{description}, {invoice.issued_on:%d %b %Y}",
        amount_rwf=total,
        service=service,
    )
    LedgerEntry.objects.create(
        gym=by.gym,
        member=member,
        kind=LedgerKind.INVOICE_ISSUED,
        amount_rwf=total,
        invoice=invoice,
        created_by=by.person,
    )
    audit.record(
        action="invoice.issued",
        summary=f"{invoice.display_number} for {total:,} RWF issued to {member.full_name}",
        gym=by.gym,
        actor=by.person,
        target=invoice,
        details={"service": str(service.public_id), "quantity": quantity, "total_rwf": total},
    )
    saved_payment = None
    if payment is not None:
        saved_payment = _create_payment(
            by=by, invoice=invoice, payment=payment, idempotency_key=idempotency_key
        )
    return SessionSale(invoice=invoice, payment=saved_payment)


@transaction.atomic
def record_payment(
    *, by: StaffAssignment, invoice: Invoice, payment: PaymentInput, idempotency_key
) -> Payment:
    """
    Record money received towards an invoice. Front-desk roles.

    If the same form arrives twice, the first payment is returned and nothing
    new is recorded. Raises InvalidDetails for wrong values.
    """
    require_role(by, FRONT_DESK_ROLES)
    _require_payments(by.gym)
    _same_gym(by, invoice)
    _lock_billing(by.gym)

    earlier = Payment.objects.for_gym(by.gym).filter(idempotency_key=idempotency_key).first()
    if earlier is not None:
        return earlier
    return _create_payment(by=by, invoice=invoice, payment=payment, idempotency_key=idempotency_key)


@transaction.atomic
def reverse_payment(*, by: StaffAssignment, payment: Payment, reason: str) -> Reversal:
    """
    Cancel a payment that was recorded wrongly. Owner only.

    Nothing is deleted: the payment stays, marked as reversed, and the ledger
    gets a new line that puts the amount back onto what the member owes.
    """
    require_role(by, OWNER_ONLY)
    _require_payments(by.gym)
    _same_gym(by, payment)
    _lock_billing(by.gym)

    reason = " ".join((reason or "").split())
    if not reason:
        raise InvalidDetails("reason", "required")
    if Reversal.objects.for_gym(by.gym).filter(payment=payment).exists():
        raise AlreadyReversed(f"{payment.display_number} has already been reversed.")

    reversal = Reversal.objects.create(
        gym=by.gym, payment=payment, reason=reason[:300], reversed_by=by.person
    )
    allocation = (
        Allocation.objects.for_gym(by.gym).filter(payment=payment).select_related("invoice").first()
    )
    LedgerEntry.objects.create(
        gym=by.gym,
        member=payment.member,
        kind=LedgerKind.PAYMENT_REVERSED,
        amount_rwf=payment.amount_rwf,
        invoice=allocation.invoice if allocation else None,
        payment=payment,
        created_by=by.person,
    )
    audit.record(
        action="payment.reversed",
        summary=(
            f"{payment.display_number} ({payment.amount_rwf:,} RWF from "
            f"{payment.member.full_name}) was reversed: {reason[:120]}"
        ),
        gym=by.gym,
        actor=by.person,
        target=payment,
        details={"amount_rwf": payment.amount_rwf, "reason": reason[:300]},
    )
    return reversal


# --- Figures for the owner --------------------------------------------------


def _live_payments(gym: Gym, start: date, end: date):
    return Payment.objects.for_gym(gym).filter(
        received_on__range=(start, end), reversal__isnull=True
    )


def collected_between(gym: Gym, start: date, end: date) -> int:
    """Money received between two days (both included), leaving out reversed payments."""
    return _live_payments(gym, start, end).aggregate(sum=Sum("amount_rwf"))["sum"] or 0


def collected_per_day(gym: Gym, start: date, end: date) -> list[tuple[date, int]]:
    """Money received on each day between two days (both included), reversals left out."""
    totals = dict(
        _live_payments(gym, start, end)
        .values("received_on")
        .annotate(amount=Sum("amount_rwf"))
        .values_list("received_on", "amount")
    )
    days, day = [], start
    while day <= end:
        days.append((day, totals.get(day, 0) or 0))
        day += timedelta(days=1)
    return days


def collected_today_by_kind(gym: Gym, day: date) -> dict:
    """Today's money split into cash and mobile money (and anything else)."""
    rows = dict(
        _live_payments(gym, day, day)
        .values("method")
        .annotate(amount=Sum("amount_rwf"))
        .values_list("method", "amount")
    )
    cash = rows.pop(PaymentMethod.CASH, 0) or 0
    mobile = sum(rows.pop(m, 0) or 0 for m in MOBILE_MONEY)
    return {"cash": cash, "mobile": mobile, "other": sum(v or 0 for v in rows.values())}


def collected_by_method(gym: Gym, start: date, end: date) -> list[dict]:
    """Money received between two days, per payment method, largest first."""
    labels = dict(PaymentMethod.choices)
    rows = (
        _live_payments(gym, start, end)
        .values("method")
        .annotate(amount=Sum("amount_rwf"), count=Count("id"))
        .order_by("-amount")
    )
    return [{"label": labels.get(r["method"], r["method"]), **r} for r in rows]


def sales_between(gym: Gym, start: date, end: date, name: str = ""):
    """
    Every membership sold between two days, newest first, one row per sale.

    A sale is an invoice line for a membership: what was sold, to whom, for
    how much, whether or not it has been paid yet. A cancelled sale is left
    out, because it was undone and is no longer a sale.

    `name` narrows the list to members whose name contains it.
    """
    lines = (
        InvoiceLine.objects.for_gym(gym)
        .filter(
            invoice__issued_on__range=(start, end),
            membership__isnull=False,
            membership__cancelled_at__isnull=True,
        )
        .select_related("invoice", "invoice__member", "membership")
        .order_by("-invoice__issued_on", "-id")
    )
    name = " ".join((name or "").split())
    return lines.filter(invoice__member__full_name__icontains=name) if name else lines


def sales_by_package(gym: Gym, start: date, end: date) -> list[dict]:
    """
    Memberships sold between two days, per package: how many and their value.

    This is what was sold (invoiced), whether or not it has been paid yet.
    """
    rows = (
        InvoiceLine.objects.for_gym(gym)
        .filter(invoice__issued_on__range=(start, end), membership__isnull=False)
        .values("membership__package_name")
        .annotate(amount=Sum("amount_rwf"), count=Count("id"))
        .order_by("-amount")
    )
    return [
        {"label": r["membership__package_name"], "amount": r["amount"], "count": r["count"]}
        for r in rows
    ]


def balances_for(gym: Gym, member_ids) -> dict[int, int]:
    """What each of these members owes, in one query. Members owing nothing are left out."""
    rows = (
        LedgerEntry.objects.for_gym(gym)
        .filter(member_id__in=list(member_ids))
        .values("member_id")
        .annotate(balance=Sum("amount_rwf"))
    )
    return {r["member_id"]: r["balance"] for r in rows if r["balance"] > 0}


# --- Shifts: what a receptionist hands over ---------------------------------------


def _day_start(at=None):
    local = timezone.localtime(at or timezone.now())
    return local.replace(hour=0, minute=0, second=0, microsecond=0)


def shift_start(gym: Gym, person) -> datetime:
    """When the person's current shift began: their last close today, or midnight."""
    midnight = _day_start()
    last = (
        ShiftClose.objects.for_gym(gym)
        .filter(person=person, closed_at__gte=midnight)
        .order_by("-closed_at")
        .values_list("closed_at", flat=True)
        .first()
    )
    return last or midnight


@dataclass(frozen=True)
class ShiftSummary:
    started_at: datetime
    cash_rwf: int
    mtn_rwf: int
    airtel_rwf: int
    other_rwf: int
    payments: int
    sales: int

    @property
    def mobile_money_rwf(self) -> int:
        return self.mtn_rwf + self.airtel_rwf

    @property
    def total_rwf(self) -> int:
        return self.cash_rwf + self.mobile_money_rwf + self.other_rwf


def shift_summary(gym: Gym, person, since=None) -> ShiftSummary:
    """Money the person received since the start of their shift (reversed payments left out)."""
    since = since or shift_start(gym, person)
    payments = Payment.objects.for_gym(gym).filter(
        received_by=person, created_at__gte=since, reversal__isnull=True
    )
    by_method = dict(
        payments.values("method").annotate(total=Sum("amount_rwf")).values_list("method", "total")
    )
    # Shop sales are money in the same drawer (decision 0068).
    for method, total in shop.takings_by_method(gym, person, since).items():
        by_method[method] = (by_method.get(method) or 0) + total
    mtn = by_method.pop(PaymentMethod.MTN_MOMO, 0) or 0
    airtel = by_method.pop(PaymentMethod.AIRTEL_MONEY, 0) or 0
    cash = by_method.pop(PaymentMethod.CASH, 0) or 0
    return ShiftSummary(
        started_at=since,
        cash_rwf=cash,
        mtn_rwf=mtn,
        airtel_rwf=airtel,
        other_rwf=sum(v or 0 for v in by_method.values()),
        payments=payments.count(),
        sales=Invoice.objects.for_gym(gym).filter(created_by=person, created_at__gte=since).count(),
    )


@dataclass(frozen=True)
class LeftOpen:
    """
    How much unfinished work a shift is handing on: people who signed up and
    have not paid, massage requests nobody has answered, and invoices with
    money still owed.

    Counts only. Closing a shift settles none of these; they stay on the desk's
    home page for whoever is on next. The numbers are kept so the owner can see
    what each shift passed along.
    """

    signups: int = 0
    massages: int = 0
    part_paid: int = 0


@transaction.atomic
def close_shift(
    *, by: StaffAssignment, left_open: LeftOpen | None = None, counted_cash_rwf: int | None = None
) -> ShiftClose:
    """Close the person's shift and record what they hand over, and the cash they counted."""
    require_role(by, FRONT_DESK_ROLES)
    if counted_cash_rwf is not None and not 0 <= counted_cash_rwf <= 100_000_000:
        raise InvalidDetails("counted_cash_rwf", "out_of_range")
    _lock_billing(by.gym)
    summary = shift_summary(by.gym, by.person)
    still_open = left_open or LeftOpen()
    closed = ShiftClose.objects.create(
        gym=by.gym,
        person=by.person,
        started_at=summary.started_at,
        cash_rwf=summary.cash_rwf,
        mobile_money_rwf=summary.mobile_money_rwf,
        other_rwf=summary.other_rwf,
        payments=summary.payments,
        left_signups=still_open.signups,
        left_massages=still_open.massages,
        left_part_paid=still_open.part_paid,
        counted_cash_rwf=counted_cash_rwf,
    )
    audit.record(
        action="shift.closed",
        summary=f"{by.person.full_name} closed their shift: {summary.cash_rwf:,} RWF cash",
        gym=by.gym,
        actor=by.person,
        target=closed,
        details={
            "cash_rwf": summary.cash_rwf,
            "counted_cash_rwf": counted_cash_rwf,
            "total_rwf": summary.total_rwf,
            "left_open": closed.left_open,
        },
    )
    return closed


def cash_by_person_today(gym: Gym) -> list[dict]:
    """For the owner: cash each person received today, and whether their shift is closed."""
    midnight = _day_start()
    rows = (
        Payment.objects.for_gym(gym)
        .filter(created_at__gte=midnight, reversal__isnull=True, method=PaymentMethod.CASH)
        .values("received_by", "received_by__full_name")
        .annotate(cash=Sum("amount_rwf"))
    )
    closes = {}
    for close in ShiftClose.objects.for_gym(gym).filter(closed_at__gte=midnight):
        closes.setdefault(close.person_id, close)  # newest first
    result = []
    for row in rows:
        person_id = row["received_by"]
        last = closes.get(person_id)
        open_cash = row["cash"] or 0
        if last is not None:
            open_cash = shift_summary(gym, last.person, since=last.closed_at).cash_rwf
        result.append(
            {
                "name": row["received_by__full_name"] or "—",
                "cash_rwf": row["cash"] or 0,
                "closed_at": last.closed_at if last else None,
                "open_cash_rwf": open_cash,
            }
        )
    return sorted(result, key=lambda r: -r["cash_rwf"])


# --- The receipt, sent rather than printed ------------------------------------


@dataclass(frozen=True)
class ReceiptMessage:
    """
    A receipt written out for the member's phone.

    Less paper is the point: the receptionist presses one button and the
    gym's own WhatsApp opens with the receipt already typed. Nothing is sent
    by the system.
    """

    text: str
    whatsapp_url: str
    sms_url: str


def receipt_message(*, gym: Gym, payment: Payment, invoice: Invoice) -> ReceiptMessage:
    """Write the receipt out as a short message, and the links that send it."""
    what = ", ".join(line.description for line in invoice.lines.all())
    owing = outstanding_on(invoice)
    lines = [
        gym.name,
        f"Receipt {payment.display_number} · {payment.received_on:%d %b %Y}",
        f"{payment.member.full_name}",
        f"{payment.amount_rwf:,} RWF paid by {payment.get_method_display()}",
    ]
    if what:
        lines.append(f"For: {what}")
    lines.append(
        "Paid in full. Thank you." if owing == 0 else f"Still to pay: {owing:,} RWF. Thank you."
    )
    text = "\n".join(lines)
    phone = payment.member.person.phone
    return ReceiptMessage(
        text=text,
        whatsapp_url=messaging.whatsapp_url(phone, text),
        sms_url=messaging.sms_url(phone, text),
    )


# --- EBM receipt numbers (decision 0063) --------------------------------------------


def ebm_number_for(payment: Payment) -> EbmNumber | None:
    """The newest EBM number typed for this payment, or None."""
    return EbmNumber.objects.for_gym(payment.gym).filter(payment=payment).first()


@transaction.atomic
def record_ebm_number(
    *, by: StaffAssignment, payment: Payment, number: str, reason: str = ""
) -> EbmNumber:
    """
    Note the RRA receipt (EBM) number the gym printed for this payment. A newer
    number replaces an older one only with a reason; nothing is ever erased.
    """
    require_role(by, FRONT_DESK_ROLES)
    _same_gym(by, payment)
    number = " ".join((number or "").split()).upper()
    if not number or len(number) > 40:
        raise InvalidDetails("ebm_number", "required")
    reason = " ".join((reason or "").split())
    current = ebm_number_for(payment)
    if current is not None:
        if current.number == number:
            return current
        if not reason:
            raise InvalidDetails("ebm_reason", "required")
    saved = EbmNumber.objects.create(
        gym=by.gym, payment=payment, number=number, reason=reason[:200], recorded_by=by.person
    )
    audit.record(
        action="payment.ebm_number",
        summary=f"EBM number {number} noted for {payment.display_number}"
        + (f" (was {current.number}: {reason[:80]})" if current else ""),
        gym=by.gym,
        actor=by.person,
        target=payment,
        details={"number": number, "replaces": current.number if current else None},
    )
    return saved


def payments_without_ebm(gym: Gym, since: date):
    """Payments from `since` with no EBM number yet and not reversed, oldest first."""
    return (
        Payment.objects.for_gym(gym)
        .filter(received_on__gte=since, reversal__isnull=True, ebm_numbers__isnull=True)
        .select_related("member__person")
        .order_by("number")
    )
