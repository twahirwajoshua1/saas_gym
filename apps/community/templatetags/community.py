from django import template
from django.urls import reverse

register = template.Library()


@register.simple_tag(takes_context=True)
def curl(context, name, *args):
    """
    The address of a community page. The same pages are reached three ways (a
    member's card, an employee's card, a coach's staff login); the page being
    shown knows which, so a link only needs the page's name.
    """
    kind = context["ck"]
    token = context.get("ct")
    route = f"community:{kind}_{name}"
    args = [a for a in args if a != ""]
    return reverse(route, args=([token] if kind != "s" else []) + list(args))
