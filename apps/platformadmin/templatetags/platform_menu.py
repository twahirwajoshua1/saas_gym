from django import template

from apps.community import moderation

register = template.Library()


@register.simple_tag(takes_context=True)
def open_reports(context):
    """How many community reports are waiting (shown beside Reports in the platform menu)."""
    return moderation.open_count(context["request"].user)
