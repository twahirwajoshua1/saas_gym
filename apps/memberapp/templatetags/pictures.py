"""
Example photos for what a gym offers (classes, massages, places) and for muscle groups.

Until a gym uploads its own photos, each thing gets an example photo chosen from its
name (supplied by Joshua, 2026-12-24). They do not show the gym itself or its staff, so
a named coach never gets one: a stranger's face beside a real name would be false.
Everything goes through `picture_for`, so a gym's own photos can take over in one place.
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

FALLBACK = {"class": "class", "massage": "massage", "place": "strength", "service": "strength"}

# There is no photo for "core" yet, so those exercises show none.
MUSCLES = {
    "chest": "chest",
    "back": "back",
    "legs": "legs",
    "shoulders": "shoulders",
    "arms": "arms",
    "glutes": "glutes",
    "whole": "class",
}


def _address(picture: str, size: str) -> str:
    """`small` (256 px) is for lists, to spare mobile data; `large` is 560 px."""
    folder = "img/pictures" if size == "large" else "img/pictures/small"
    return static(f"{folder}/{picture}.webp")


@register.simple_tag
def picture_for(name: str, kind: str = "class", size: str = "small") -> str:
    """The address of the example photo for a class, massage, place or service."""
    text = (name or "").lower()
    for picture, words in WORDS:
        if any(word in text for word in words):
            return _address(picture, size)
    return _address(FALLBACK.get(kind, "class"), size)


@register.simple_tag
def muscle_picture(group: str) -> str:
    """The photo with that muscle group marked in blue, or "" when there is none."""
    return _address(MUSCLES[group], "small") if group in MUSCLES else ""


@register.simple_tag
def periods(rows, columns):
    """
    For the phone's plan chooser: how many plans each period sells, and which tab
    opens first (Monthly when it sells something, as in the mockups; else the first
    period that does). Tabs with nothing are hidden.
    """
    counts = [
        sum(1 for row in rows if (row.cells[i].can_pick or row.cells[i].can_pick_day))
        for i in range(len(columns))
    ]
    start = next((i for i, label in enumerate(columns) if label == "Monthly" and counts[i]), None)
    if start is None:
        start = next((i for i, n in enumerate(counts) if n), 0)
    return {"counts": counts, "start": start + 1}
