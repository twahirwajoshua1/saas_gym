from django.apps import AppConfig


class CommunityConfig(AppConfig):
    """
    The community: people from every gym meeting in one place. Its tables are
    shared across the country and hold only what a person chose to share; gym
    data stays locked to each gym (see docs/plans/community-build.md).
    """

    name = "apps.community"
    verbose_name = "Community"
