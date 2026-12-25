"""Paying from the member's phone into the gym's own MTN or Airtel account. Decision 0062.

No request leaves the machine: `providers.send` is replaced by a fake provider
that answers the way MTN's and Airtel's documented services do.
"""

import json
import uuid

import pytest
from django.db import connection as db
from django.urls import reverse
from django.utils import timezone

from apps.billing import services as billing
from apps.billing.models import Payment
from apps.members import services as member_services
from apps.members.services import InvalidDetails, MemberDetails
from apps.mobilemoney import providers, services
from apps.mobilemoney.models import Connection, PayRequest, RequestStatus
from apps.modules import services as module_services
from apps.modules.catalog import PAYMENTS_FINANCE

pytestmark = pytest.mark.django_db


class FakeProvider:
    """Answers like MTN or Airtel. `status` is what the next check reports."""

    def __init__(self):
        self.calls = []
        self.status = "PENDING"
        self.keys_ok = True

    def __call__(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        if url.endswith("/collection/token/") or url.endswith("/auth/oauth2/token"):
            if not self.keys_ok:
                return Answer(401, {"error": "invalid"})
            return Answer(200, {"access_token": "tok", "expires_in": 3600})
        if url.endswith("/requesttopay"):
            return Answer(202, {})
        if "/requesttopay/" in url:
            return Answer(200, {"status": self.status, "financialTransactionId": "MTN-777"})
        if url.endswith("/merchant/v1/payments/"):
            return Answer(200, {"status": {"success": True}})
        if "/standard/v1/payments/" in url:
            return Answer(
                200, {"data": {"transaction": {"status": self.status, "airtel_money_id": "AM-9"}}}
            )
        return Answer(404, {})


class Answer:
    def __init__(self, status_code, data):
        self.status_code, self._data = status_code, data

    def json(self):
        return self._data


@pytest.fixture
def fake(monkeypatch):
    provider = FakeProvider()
    monkeypatch.setattr(providers, "send", provider)
    return provider


@pytest.fixture
def owner(make_gym):
    staff = make_gym("Alpha Fitness", "0788000001", "Aline Uwase")
    module_services.enable_module(gym=staff.gym, code=PAYMENTS_FINANCE)
    return staff


@pytest.fixture
def member(owner):
    return member_services.register_member(
        by=owner.assignment, phone="0788111222", details=MemberDetails(full_name="Eric Mugisha")
    )


@pytest.fixture
def invoice(owner, member):
    package = member_services.create_package(
        by=owner.assignment,
        name="Monthly",
        price_rwf=30000,
        duration_count=1,
        duration_unit="month",
    )
    sale = billing.sell_membership(
        by=owner.assignment,
        member=member,
        package=package,
        start_date=timezone.localdate(),
        idempotency_key=uuid.uuid4(),
        payment=None,
    )
    return sale.invoice


def connect_mtn(owner, fake, *, on=True):
    connection = services.save_connection(
        by=owner.assignment,
        provider="mtn",
        base_url="https://sandbox.momodeveloper.mtn.com",
        username="api-user",
        secret="api-key-secret",
        subscription_key="sub-key",
        target_environment="mtnrwanda",
    )
    if on:
        services.switch(by=owner.assignment, connection=connection, on=True)
    return connection


def test_saving_keys_tests_them_with_the_provider(owner, fake):
    connection = connect_mtn(owner, fake, on=False)
    assert connection.tested_ok_at is not None and connection.last_error == ""
    assert not connection.ready  # the owner still switches it on


def test_keys_the_provider_refuses_are_saved_but_never_used(owner, fake):
    fake.keys_ok = False
    connection = connect_mtn(owner, fake, on=False)
    assert connection.tested_ok_at is None
    assert "refused" in connection.last_error
    with pytest.raises(InvalidDetails):
        services.switch(by=owner.assignment, connection=connection, on=True)


def test_the_secret_keys_are_not_readable_in_the_database(owner, fake):
    connect_mtn(owner, fake)
    with db.cursor() as cursor:
        cursor.execute(
            "SELECT secret_encrypted, subscription_key_encrypted FROM mobilemoney_connection"
        )
        stored = " ".join(cursor.fetchone())
    assert "api-key-secret" not in stored and "sub-key" not in stored


def test_only_the_owner_connects_an_account(owner, add_staff, fake):
    from django.core.exceptions import PermissionDenied

    from apps.gyms.models import Role

    desk = add_staff(owner.gym, "0788000009", Role.RECEPTIONIST)
    with pytest.raises(PermissionDenied):
        services.save_connection(
            by=desk.assignment,
            provider="airtel",
            base_url="https://openapiuat.airtel.africa",
            username="id",
            secret="s",
        )


def test_the_member_gets_the_prompt_for_what_they_owe(owner, member, invoice, fake):
    connect_mtn(owner, fake)
    request = services.ask_member_to_pay(member=member, invoice=invoice, phone="0788111222")
    method, url, kwargs = [c for c in fake.calls if c[1].endswith("/requesttopay")][0]
    assert kwargs["headers"]["X-Reference-Id"] == str(request.public_id)
    assert kwargs["headers"]["X-Target-Environment"] == "mtnrwanda"
    assert kwargs["json"]["amount"] == "30000" and kwargs["json"]["currency"] == "RWF"
    assert kwargs["json"]["payer"] == {"partyIdType": "MSISDN", "partyId": "250788111222"}
    assert request.status == RequestStatus.WAITING


def test_paid_records_the_payment_and_receipt_once(owner, member, invoice, fake):
    connect_mtn(owner, fake)
    request = services.ask_member_to_pay(member=member, invoice=invoice, phone="0788111222")
    fake.status = "SUCCESSFUL"
    services.check(request, force=True)
    services.check(PayRequest.objects.get(pk=request.pk), force=True)
    payments = Payment.objects.for_gym(owner.gym)
    assert payments.count() == 1
    payment = payments.get()
    assert payment.method == "mtn_momo" and payment.reference == "MTN-777"
    assert payment.received_by is None and billing.outstanding_on(invoice) == 0
    assert PayRequest.objects.get(pk=request.pk).status == RequestStatus.PAID


def test_still_waiting_records_nothing(owner, member, invoice, fake):
    connect_mtn(owner, fake)
    request = services.ask_member_to_pay(member=member, invoice=invoice, phone="0788111222")
    services.check(request, force=True)
    assert not Payment.objects.for_gym(owner.gym).exists()


def test_a_refused_payment_is_marked_not_paid(owner, member, invoice, fake):
    connect_mtn(owner, fake)
    request = services.ask_member_to_pay(member=member, invoice=invoice, phone="0788111222")
    fake.status = "FAILED"
    assert services.check(request, force=True).status == RequestStatus.FAILED


def test_a_bill_paid_another_way_meanwhile_goes_to_reception(owner, member, invoice, fake):
    connect_mtn(owner, fake)
    request = services.ask_member_to_pay(member=member, invoice=invoice, phone="0788111222")
    billing.record_payment(
        by=owner.assignment,
        invoice=invoice,
        payment=billing.PaymentInput(method="cash"),
        idempotency_key=uuid.uuid4(),
    )
    fake.status = "SUCCESSFUL"
    assert services.check(request, force=True).status == RequestStatus.CHECK_AT_DESK
    assert Payment.objects.for_gym(owner.gym).count() == 1  # only the cash


def test_one_prompt_at_a_time_for_a_bill(owner, member, invoice, fake):
    connect_mtn(owner, fake)
    services.ask_member_to_pay(member=member, invoice=invoice, phone="0788111222")
    with pytest.raises(InvalidDetails):
        services.ask_member_to_pay(member=member, invoice=invoice, phone="0788111222")


def test_an_airtel_number_needs_an_airtel_connection(owner, member, invoice, fake):
    connect_mtn(owner, fake)
    with pytest.raises(InvalidDetails) as problem:
        services.ask_member_to_pay(member=member, invoice=invoice, phone="0731234567")
    assert problem.value.reason == "provider_not_connected"


def test_airtel_gets_the_number_without_the_country_code(owner, member, invoice, fake):
    connection = services.save_connection(
        by=owner.assignment,
        provider="airtel",
        base_url="https://openapiuat.airtel.africa",
        username="client-id",
        secret="client-secret",
    )
    services.switch(by=owner.assignment, connection=connection, on=True)
    request = services.ask_member_to_pay(member=member, invoice=invoice, phone="0731234567")
    sent = [c for c in fake.calls if c[1].endswith("/merchant/v1/payments/")][0][2]
    assert sent["headers"]["X-Country"] == "RW" and sent["headers"]["X-Currency"] == "RWF"
    assert sent["json"]["subscriber"]["msisdn"] == "731234567"
    fake.status = "TS"
    assert services.check(request, force=True).status == RequestStatus.PAID


def test_nothing_shows_until_the_gym_connected(member, invoice, client):
    token = member_services.create_card_link(by=_owner_of(member), member=member)
    page = client.get(reverse("memberapp:payments", args=[token])).content.decode()
    assert reverse("memberapp:pay_now", args=[token]) not in page


def _owner_of(member):
    from apps.gyms.models import Role, StaffAssignment

    return StaffAssignment.objects.for_gym(member.gym).get(role=Role.OWNER)


def test_the_member_presses_pay_and_sees_check_your_phone(owner, member, invoice, fake, client):
    connect_mtn(owner, fake)
    token = member_services.create_card_link(by=owner.assignment, member=member)
    page = client.get(reverse("memberapp:payments", args=[token])).content.decode()
    assert "Pay 30,000 RWF now" in page
    client.post(reverse("memberapp:pay_now", args=[token]), {"phone": "0788111222"})
    page = client.get(reverse("memberapp:payments", args=[token])).content.decode()
    assert "Check your phone" in page


def test_the_callback_only_makes_us_ask_the_provider(owner, member, invoice, fake, client):
    connect_mtn(owner, fake)
    request = services.ask_member_to_pay(member=member, invoice=invoice, phone="0788111222")
    url = reverse("mobilemoney:callback", args=[owner.gym.public_id, request.public_id])
    # Somebody claims it was paid; the provider says it is still waiting.
    client.post(url, json.dumps({"status": "SUCCESSFUL"}), content_type="application/json")
    assert PayRequest.objects.get(pk=request.pk).status == RequestStatus.WAITING
    fake.status = "SUCCESSFUL"
    client.post(url, "{}", content_type="application/json")
    assert PayRequest.objects.get(pk=request.pk).status == RequestStatus.PAID


def test_another_gyms_bill_cannot_be_paid_through_this_member(owner, make_gym, invoice, fake):
    connect_mtn(owner, fake)
    other = make_gym("Bravo Fitness", "0788000002", "Bosco")
    module_services.enable_module(gym=other.gym, code=PAYMENTS_FINANCE)
    stranger = member_services.register_member(
        by=other.assignment, phone="0788333444", details=MemberDetails(full_name="Grace")
    )
    with pytest.raises(InvalidDetails):
        services.ask_member_to_pay(member=stranger, invoice=invoice, phone="0788333444")
    assert not Connection.objects.for_gym(other.gym).exists()
