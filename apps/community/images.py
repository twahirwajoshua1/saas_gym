"""
Pictures people upload to the community. The phone shrinks the picture first
(see static/js/community.js); the server refuses anything still too large,
then opens it and **re-encodes it as a new JPEG**, which removes the location
and every other hidden detail the camera wrote into it.
"""

import io

from PIL import Image, ImageOps, UnidentifiedImageError

from apps.members.services import InvalidDetails

MAX_BYTES = 400 * 1024
LONGEST_SIDE = 1280
AVATAR_SIDE = 400


def clean_photo(data: bytes, *, longest_side: int = LONGEST_SIDE) -> bytes:
    """A safe JPEG made from an upload, or InvalidDetails("photo", why)."""
    if not data:
        raise InvalidDetails("photo", "empty")
    if len(data) > MAX_BYTES:
        raise InvalidDetails("photo", "too_big")
    try:
        picture = Image.open(io.BytesIO(data))
        picture.load()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
        raise InvalidDetails("photo", "not_a_picture") from None
    picture = ImageOps.exif_transpose(picture)  # turn it upright before the tags are dropped
    picture = picture.convert("RGB")
    picture.thumbnail((longest_side, longest_side))
    out = io.BytesIO()
    picture.save(
        out, format="JPEG", quality=82, optimize=True
    )  # no exif= : nothing is carried over
    return out.getvalue()
