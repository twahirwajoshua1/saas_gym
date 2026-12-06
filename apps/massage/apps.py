from django.apps import AppConfig


class MassageConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.massage"

    def ready(self):
        """
        Tell the classes module that this one owns a trainer's massages.

        Classes sits below massage and may not read the massage diary, so
        the rule that a therapist with massages booked cannot be turned back
        into a trainer is registered from this side.
        """
        from apps.classes import services as classes
        from apps.massage.services import refuse_if_massages_booked

        classes.add_trade_guard(refuse_if_massages_booked)
