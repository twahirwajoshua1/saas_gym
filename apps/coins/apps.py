from django.apps import AppConfig


class CoinsConfig(AppConfig):
    """
    Coins (decision 0053): one wallet per person, earned only from proven events
    (a check-in, a class attended, a session held, a renewal after a message),
    each entry pointing at the record that earned it. What coins buy is the
    platform owner's decision; they are never cash or mobile money.
    """

    name = "apps.coins"
    verbose_name = "Coins"
