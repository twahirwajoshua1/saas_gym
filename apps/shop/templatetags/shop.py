"""The picture for a product: the gym's own photo, else a drawing chosen from its name."""

from django import template
from django.templatetags.static import static
from django.urls import reverse

from apps.shop.services import drawing_for

register = template.Library()


@register.simple_tag
def product_picture(product) -> str:
    has = getattr(product, "has_picture", None)
    if has is None:
        has = type(product).objects.filter(pk=product.pk, picture__isnull=False).exists()
    if has:
        return reverse("shop:picture", args=[product.public_id])
    return static(f"img/products/{drawing_for(product.name)}.svg")
