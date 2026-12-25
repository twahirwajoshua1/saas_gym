"""
Keeps a gym's provider keys unreadable in the database.

The key is made from the project's SECRET_KEY, so a copied database alone does
not reveal them. Changing SECRET_KEY means each gym enters its keys again.
"""

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings


def _fernet() -> Fernet:
    digest = hashlib.sha256(("mobile-money:" + settings.SECRET_KEY).encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def lock(text: str) -> str:
    return _fernet().encrypt(text.encode()).decode() if text else ""


def unlock(token: str) -> str:
    if not token:
        return ""
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken:
        return ""
