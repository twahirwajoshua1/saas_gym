from django import template

from apps.community import experts, moderation
from apps.platformadmin import backups, jobs

register = template.Library()


@register.simple_tag(takes_context=True)
def open_reports(context):
    """How many community reports are waiting (shown beside Reports in the platform menu)."""
    return moderation.open_count(context["request"].user)


@register.simple_tag
def nightly_warning():
    """A warning when the nightly job has not succeeded for 26 hours (empty when all is well)."""
    return jobs.late_warning()


@register.simple_tag(takes_context=True)
def open_experts(context):
    """How many badge requests are waiting."""
    return experts.open_count(context["request"].user)


@register.simple_tag
def restore_warning():
    """A warning when backups have not been proven to restore lately (decision 0074)."""
    return jobs.restore_warning()


@register.simple_tag
def backup_warnings():
    """Warnings when a backup or its copy failed, was missed, or never ran (decision 0076)."""
    return backups.warnings()
