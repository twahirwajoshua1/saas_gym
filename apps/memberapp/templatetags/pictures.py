"""
Placeholder pictures for things members book (classes, massages, places, trainers).

Until a gym uploads its own photos, each thing gets a cartoon-style drawing chosen
from its name. Everything goes through `picture_for`, so real photos can take over
in one place later.
"""

from django import template
from django.templatetags.static import static

register = template.Library()

# First match wins, so the more specific words come first.
WORDS = (
    ("yoga", ("yoga", "pilates", "stretch")),
    ("spin", ("spin", "cycl", "bike")),
    ("boxing", ("box", "kick", "martial", "karate", "taekwondo")),
    ("dance", ("dance", "zumba", "aerobic", "salsa")),
    ("strength", ("strength", "pump", "weight", "crossfit", "hiit", "circuit", "lift", "gym")),
    ("massage", ("massage",)),
    ("pool", ("pool", "swim", "lane")),
    ("run", ("run", "jog")),
    ("walk", ("walk", "hike")),
    ("row", ("row",)),
    ("sauna", ("sauna", "steam")),
    ("court", ("court", "tennis", "basket", "volley", "football", "squash")),
)

FALLBACK = {"class": "class", "trainer": "coach", "massage": "massage", "place": "court"}


@register.simple_tag
def picture_for(name: str, kind: str = "class") -> str:
    """The address of the picture for a class, massage, place or trainer."""
    text = (name or "").lower()
    if kind != "trainer":
        for picture, words in WORDS:
            if any(word in text for word in words):
                return static(f"img/pictures/{picture}.svg")
    return static(f"img/pictures/{FALLBACK.get(kind, 'class')}.svg")
