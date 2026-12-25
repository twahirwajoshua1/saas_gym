"""Noting the RRA (EBM) receipt number for a payment. Decision 0063."""

import uuid

import pytest
from django.db import connection
from django.db.utils import DatabaseError
from django.urls import reverse
from django.utils import timezone

from apps.billing import services
from apps.billing.models import EbmNumber
from apps.members import services as member_services
from apps.members.services import MemberDetails
from apps.modules import services as module_services
from apps.modules.catalog import PAYMENTS_FINANCE

pytestmark = pytest.mark.django_db


@pytest.fixture
def owner(make_gym):
    staff = make_gym("Alpha Fitness", "0788000001", "Aline Uwase")
    module_services.enable_module(gym=staff.gym, code=PAYMENTS_FINANCE)
    return staff


@pytest.fixture
def payment(owner):
    member = member_services.register_member(
        by=owner.assignment, phone="0788111222", details=MemberDetails(full_name="Eric Mugisha")
    )
    package = member_services.create_package(
        by=owner.assignment,
        name="Monthly",
        price_rwf=30000,
        duration_count=1,
        duration_unit="month",
    )
    sale = services.sell_membership(
        by=owner.assignment,
        member=member,
        package=package,
        start_date=timezone.localdate(),
        idempotency_key=uuid.uuid4(),
        payment=services.PaymentInput(method="cash"),
    )
    return sale.payment


def test_reception_notes_the_ebm_number(owner, payment):
    services.record_ebm_number(by=owner.assignment, payment=payment, number=" sdc-001 / 123 ")
    assert services.ebm_number_for(payment).number == "SDC-001 / 123"


def test_changing_a_number_needs_a_reason_and_keeps_the_old_one(owner, payment):
    services.record_ebm_number(by=owner.assignment, payment=payment, number="111")
    with pytest.raises(services.InvalidDetails):
        services.record_ebm_number(by=owner.assignment, payment=payment, number="112")
    services.record_ebm_number(
        by=owner.assignment, payment=payment, number="112", reason="Typing mistake"
    )
    assert services.ebm_number_for(payment).number == "112"
    assert EbmNumber.objects.for_gym(owner.gym).count() == 2


def test_ebm_numbers_are_permanent(owner, payment):
    saved = services.record_ebm_number(by=owner.assignment, payment=payment, number="111")
    with pytest.raises(DatabaseError), connection.cursor() as cursor:
        cursor.execute("DELETE FROM billing_ebmnumber WHERE id = %s", [saved.id])


def test_another_gym_cannot_note_a_number_on_this_payment(make_gym, payment):
    from django.core.exceptions import PermissionDenied

    other = make_gym("Bravo Fitness", "0788000002", "Bosco")
    with pytest.raises(PermissionDenied):
        services.record_ebm_number(by=other.assignment, payment=payment, number="1")


def test_payments_without_a_number_are_listed_until_one_is_added(owner, payment):
    week = timezone.localdate()
    assert list(services.payments_without_ebm(owner.gym, week)) == [payment]
    services.record_ebm_number(by=owner.assignment, payment=payment, number="111")
    assert list(services.payments_without_ebm(owner.gym, week)) == []


def test_the_receipt_page_takes_the_number(owner, payment, sign_in):
    client = sign_in(owner)
    client.post(reverse("billing:ebm_number", args=[payment.public_id]), {"number": "777"})
    page = client.get(reverse("billing:receipt", args=[payment.public_id])).content.decode()
    assert "EBM receipt" in page and "777" in page
