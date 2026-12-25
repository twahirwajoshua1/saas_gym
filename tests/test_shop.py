"""The gym's shop and its stock. Decision 0068."""

import uuid
from datetime import timedelta

import pytest
from django.db import connection
from django.db.utils import DatabaseError
from django.urls import reverse
from django.utils import timezone

from apps.billing import services as billing
from apps.gyms import plans as gym_plans
from apps.gyms.models import Role
from apps.members.services import InvalidDetails
from apps.modules import services as module_services
from apps.modules.catalog import INVENTORY_MAINTENANCE, PAYMENTS_FINANCE
from apps.shop import services
from apps.shop.models import StockMove

pytestmark = pytest.mark.django_db


@pytest.fixture
def owner(make_gym):
    staff = make_gym("Alpha Fitness", "0788000001", "Aline Uwase")
    module_services.enable_module(gym=staff.gym, code=PAYMENTS_FINANCE)
    module_services.enable_module(gym=staff.gym, code=INVENTORY_MAINTENANCE)
    return staff


@pytest.fixture
def water(owner):
    product = services.save_product(by=owner.assignment, name="Water 500 ml", price_rwf="500")
    services.receive(by=owner.assignment, product=product, quantity=24)
    return product


def stock_of(gym, product):
    return next(s.in_stock for s in services.shelf(gym, active_only=False) if s.product == product)


def test_selling_takes_from_the_shelf_and_counts_in_the_shift(owner, water):
    sale = services.sell(
        by=owner.assignment,
        quantities={str(water.public_id): "3"},
        method="cash",
        idempotency_key=uuid.uuid4(),
    )
    assert sale.total_rwf == 1500 and sale.display_number == "SHOP-000001"
    assert stock_of(owner.gym, water) == 21
    assert billing.shift_summary(owner.gym, owner.person).cash_rwf == 1500


def test_the_same_form_twice_sells_once(owner, water):
    key = uuid.uuid4()
    for _ in range(2):
        services.sell(
            by=owner.assignment,
            quantities={str(water.public_id): 1},
            method="cash",
            idempotency_key=key,
        )
    assert stock_of(owner.gym, water) == 23


def test_an_empty_shelf_never_refuses_a_customer(owner):
    cola = services.save_product(by=owner.assignment, name="Cola", price_rwf=800)
    services.sell(
        by=owner.assignment,
        quantities={str(cola.public_id): 1},
        method="cash",
        idempotency_key=uuid.uuid4(),
    )
    assert stock_of(owner.gym, cola) == -1


def test_counting_records_the_difference(owner, water):
    services.count(by=owner.assignment, product=water, on_shelf=20)
    assert stock_of(owner.gym, water) == 20
    assert StockMove.objects.for_gym(owner.gym).filter(kind="counted", change=-4).exists()


def test_a_reversal_needs_a_reason_and_puts_items_back(owner, water):
    sale = services.sell(
        by=owner.assignment,
        quantities={str(water.public_id): 2},
        method="cash",
        idempotency_key=uuid.uuid4(),
    )
    with pytest.raises(InvalidDetails):
        services.reverse(by=owner.assignment, sale=sale, reason="")
    services.reverse(by=owner.assignment, sale=sale, reason="Wrong item")
    assert stock_of(owner.gym, water) == 24
    assert billing.shift_summary(owner.gym, owner.person).cash_rwf == 0


def test_sales_are_permanent(owner, water):
    sale = services.sell(
        by=owner.assignment,
        quantities={str(water.public_id): 1},
        method="cash",
        idempotency_key=uuid.uuid4(),
    )
    with pytest.raises(DatabaseError), connection.cursor() as cursor:
        cursor.execute("UPDATE shop_sale SET total_rwf = 1 WHERE id = %s", [sale.id])


def test_reception_sells_but_does_not_change_prices(owner, water, add_staff):
    from django.core.exceptions import PermissionDenied

    desk = add_staff(owner.gym, "0788000005", Role.RECEPTIONIST)
    services.sell(
        by=desk.assignment,
        quantities={str(water.public_id): 1},
        method="mtn_momo",
        idempotency_key=uuid.uuid4(),
    )
    with pytest.raises(PermissionDenied):
        services.save_product(by=desk.assignment, name="Water 500 ml", price_rwf=1, product=water)


def test_another_gyms_product_cannot_be_sold_here(owner, water, make_gym):
    other = make_gym("Bravo", "0788000002", "Bosco")
    module_services.enable_module(gym=other.gym, code=PAYMENTS_FINANCE)
    module_services.enable_module(gym=other.gym, code=INVENTORY_MAINTENANCE)
    with pytest.raises(InvalidDetails):
        services.sell(
            by=other.assignment,
            quantities={str(water.public_id): 1},
            method="cash",
            idempotency_key=uuid.uuid4(),
        )


def test_basic_gyms_have_no_shop(owner):
    gym_plans.start(
        gym=owner.gym,
        members=10,
        actor=owner.person,
        today=timezone.localdate() - timedelta(days=40),
    )
    gym_plans.record_payment(
        gym=owner.gym, months=1, method="momo", reference="x", actor=owner.person
    )
    assert not services.shop_open(owner.gym)


def test_the_shop_page_sells(owner, water, sign_in):
    client = sign_in(owner)
    client.post(
        reverse("shop:sell"),
        {f"qty-{water.public_id}": "2", "method": "cash", "key": str(uuid.uuid4())},
    )
    page = client.get(reverse("shop:home")).content.decode()
    assert "SHOP-000001" in page and "22 on the shelf" in page


def test_each_product_shows_a_picture_and_the_gym_can_use_its_own_photo(owner, water, sign_in):
    import io

    from PIL import Image

    assert services.drawing_for("Whey protein 1kg") == "tub"
    assert services.drawing_for("Gym T-shirt") == "shirt"
    assert services.drawing_for("Something else") == "item"
    client = sign_in(owner)
    page = client.get(reverse("shop:home")).content.decode()
    assert "img/products/water.svg" in page
    photo = io.BytesIO()
    Image.new("RGB", (800, 600), "blue").save(photo, "JPEG")
    photo.seek(0)
    photo.name = "water.jpg"
    client.post(reverse("shop:product_save"), {"product": str(water.public_id), "picture": photo})
    page = client.get(reverse("shop:home")).content.decode()
    assert reverse("shop:picture", args=[water.public_id]) in page
    assert (
        client.get(reverse("shop:picture", args=[water.public_id]))["Content-Type"] == "image/jpeg"
    )
