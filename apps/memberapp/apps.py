from django.apps import AppConfig


class MemberAppConfig(AppConfig):
    """
    What members themselves see: their card, opened from a private link, and
    the same information as JSON (the first API endpoint).
    """

    name = "apps.memberapp"
    verbose_name = "Member app"

    def ready(self):
        # The joining pages (in the members module, below attendance) greet somebody
        # who has not visited for a while; this is how they learn the last visit.
        from apps.attendance import services as attendance
        from apps.members import services as members

        members.register_last_visit_source(attendance.last_seen_for)
