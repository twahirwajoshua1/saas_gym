from django.apps import AppConfig
from django.db.models.signals import post_save


class CommunityConfig(AppConfig):
    """
    The community: people from every gym meeting in one place. Its tables are
    shared across the country and hold only what a person chose to share; gym
    data stays locked to each gym (see docs/plans/community-build.md).
    """

    name = "apps.community"
    verbose_name = "Community"

    def ready(self):
        from apps.attendance.models import CheckIn
        from apps.community import receivers

        post_save.connect(
            receivers.tally_check_in,
            sender=CheckIn,
            dispatch_uid="community_tally_check_in",
        )
