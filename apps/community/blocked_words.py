"""
Words that may not be used in posts, usernames, profile text or messages.

English only for now; Kinyarwanda comes later. A word counts only when it stands
alone ("class" is fine even though it contains a short word of its own). Joshua
extends this list; keep each word lower case.
"""

import re

BLOCKED_WORDS = frozenset(
    {
        "fuck",
        "fucking",
        "fucker",
        "shit",
        "bitch",
        "bastard",
        "asshole",
        "dick",
        "pussy",
        "slut",
        "whore",
        "cunt",
        "nigger",
        "nigga",
        "faggot",
        "retard",
    }
)

_PATTERN = re.compile(
    r"(?<![a-z0-9])(" + "|".join(sorted(map(re.escape, BLOCKED_WORDS))) + r")(?![a-z0-9])",
    re.IGNORECASE,
)


def contains_blocked_word(text: str) -> bool:
    """True when the text holds a blocked word as a whole word, in any letter case."""
    # Usernames use _ and . between words, so those count as breaks too.
    cleaned = (text or "").replace("_", " ").replace(".", " ")
    return _PATTERN.search(cleaned) is not None
