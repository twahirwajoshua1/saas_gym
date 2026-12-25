"""The shop page: sell at the desk, and (for managers) products and stock. Decision 0068."""

import uuid

from django.contrib import messages
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy as _lazy
from django.views.decorators.http import require_POST

from apps.gyms.permissions import FRONT_DESK_ROLES, MANAGER_ROLES, OWNER_ONLY
from apps.gyms.tenancy import gym_required
from apps.members.services import InvalidDetails
from apps.modules import plans
from apps.modules.catalog import INVENTORY_MAINTENANCE
from apps.modules.decorators import feature_required, module_required
from apps.shop import services
from apps.shop.models import METHODS, Product, Sale

PROBLEMS = {
    "quantity": _lazy("Choose how many of something first."),
    "method": _lazy("Choose how they paid."),
    "name": _lazy("Give the product a name nobody else here uses."),
    "price_rwf": _lazy("Write the price in francs."),
    "on_shelf": _lazy("Write how many you counted."),
    "reason": _lazy("Say why the sale is reversed."),
    "picture": _lazy("That photo cannot be used. Take a JPEG or PNG photo."),
    "sale": _lazy("That sale was already reversed."),
}


def _problem(request, error: InvalidDetails) -> None:
    messages.error(request, str(PROBLEMS.get(error.field, _("Check and try again."))))


@gym_required(*FRONT_DESK_ROLES)
@module_required(INVENTORY_MAINTENANCE)
@feature_required(plans.SHOP)
def shop(request):
    return render(
        request,
        "shop/shop.html",
        {
            "shelf": services.shelf(request.gym, active_only=False),
            "methods": METHODS,
            "today": list(services.sales_since(request.gym, services.today_start())),
            "key": uuid.uuid4(),
            "nav_section": "shop",
        },
    )


@gym_required(*FRONT_DESK_ROLES)
@module_required(INVENTORY_MAINTENANCE)
@require_POST
def sell(request):
    quantities = {
        key[4:]: value for key, value in request.POST.items() if key.startswith("qty-") and value
    }
    try:
        sale = services.sell(
            by=request.assignment,
            quantities=quantities,
            method=request.POST.get("method", ""),
            idempotency_key=request.POST.get("key") or uuid.uuid4(),
        )
    except InvalidDetails as error:
        _problem(request, error)
    else:
        messages.success(
            request,
            _("Sold: %(n)s, %(total)s RWF.")
            % {"n": sale.display_number, "total": f"{sale.total_rwf:,}"},
        )
    return redirect("shop:home")


@gym_required(*MANAGER_ROLES)
@module_required(INVENTORY_MAINTENANCE)
@require_POST
def product_save(request):
    product = None
    if request.POST.get("product"):
        product = get_object_or_404(
            Product.objects.for_gym(request.gym), public_id=request.POST["product"]
        )
    try:
        if request.POST.get("action") in ("on", "off") and product is not None:
            services.switch_product(
                by=request.assignment, product=product, on=request.POST["action"] == "on"
            )
        else:
            if request.POST.get("name") or product is None:
                product = services.save_product(
                    by=request.assignment,
                    name=request.POST.get("name", ""),
                    price_rwf=request.POST.get("price_rwf", ""),
                    product=product,
                )
            photo = request.FILES.get("picture")
            if photo:
                services.save_picture(by=request.assignment, product=product, data=photo.read())
    except InvalidDetails as error:
        _problem(request, error)
    else:
        messages.success(request, _("Saved."))
    return redirect("shop:home")


@gym_required(*MANAGER_ROLES)
@module_required(INVENTORY_MAINTENANCE)
@require_POST
def stock(request, public_id):
    product = get_object_or_404(Product.objects.for_gym(request.gym), public_id=public_id)
    try:
        if request.POST.get("action") == "received":
            services.receive(
                by=request.assignment, product=product, quantity=request.POST.get("quantity")
            )
        else:
            services.count(
                by=request.assignment, product=product, on_shelf=request.POST.get("quantity")
            )
    except InvalidDetails as error:
        _problem(request, error)
    else:
        messages.success(request, _("Stock saved."))
    return redirect("shop:home")


@gym_required(*OWNER_ONLY)
@module_required(INVENTORY_MAINTENANCE)
@require_POST
def reverse(request, public_id):
    sale = get_object_or_404(Sale.objects.for_gym(request.gym), public_id=public_id)
    try:
        services.reverse(by=request.assignment, sale=sale, reason=request.POST.get("reason", ""))
    except InvalidDetails as error:
        _problem(request, error)
    else:
        messages.success(request, _("Reversed. The items are back on the shelf."))
    return redirect("shop:home")


@gym_required(*FRONT_DESK_ROLES)
def picture(request, public_id):
    """A product's own photo. Not personal data."""
    product = get_object_or_404(
        Product.objects.for_gym(request.gym).only("picture"), public_id=public_id
    )
    if not product.picture:
        raise Http404("No photo.")
    response = HttpResponse(bytes(product.picture), content_type="image/jpeg")
    response["Cache-Control"] = "private, max-age=3600"
    return response
