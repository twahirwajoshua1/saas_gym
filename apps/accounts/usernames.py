"""
Usernames: how staff and company officers sign in.

A username is made from the person's name, for example "aline.uwase", and is
unique across the whole platform (there is one sign-in page for every gym). If
the name is taken the newer person gets a number: "aline.uwase2". Only letters,
digits, dots and dashes; always lower case; never containing "@" (that is how
an email is told apart) and never only digits.
"""

import re
import unicodedata

MAX_LENGTH = 40
_ALLOWED = re.compile(r"^[a-z0-9][a-z0-9.\-]*$")


def _plain(text: str) -> str:
    """Lower case, without accents ("Écarre" becomes "ecarre"), letters and digits only."""
    text = unicodedata.normalize("NFKD", text or "")
    text = text.encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"[^a-z0-9]", "", text)


def base_from_name(full_name: str) -> str:
    """first.last from a full name; one name alone is used as it is."""
    words = [w for w in (_plain(part) for part in (full_name or "").split()) if w]
    if not words:
        return "user"
    base = words[0] if len(words) == 1 else f"{words[0]}.{words[-1]}"
    return base[: MAX_LENGTH - 4]  # room for a number


def clean(text: str) -> str:
    """The username as stored: trimmed and lower case."""
    return (text or "").strip().lower()


def is_valid(username: str) -> bool:
    return (
        0 < len(username) <= MAX_LENGTH
        and bool(_ALLOWED.match(username))
        and not username.isdigit()
    )


def unique_username(full_name: str, *, taken) -> str:
    """
    A free username for this name. `taken` says whether a username is in use:
    a function that takes a username and returns True or False.
    """
    base = base_from_name(full_name)
    if not taken(base):
        return base
    number = 2
    while taken(f"{base}{number}"):
        number += 1
    return f"{base}{number}"
