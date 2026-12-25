"""
What a gym decides about its members' web app, and the member's photo.

Settings are the owner's: they carry money (the invite and streak discounts
come out of the gym's own pocket) and the rules for who is let in.
"""

import io
import re
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.core.exceptions import PermissionDenied
from django.db import models, transaction
from django.utils import timezone

from apps.audit import services as audit
from apps.core import tenant_db
from apps.gyms.districts import DISTRICTS
from apps.gyms.models import Gym, PublicListing, StaffAssignment
from apps.gyms.permissions import FRONT_DESK_ROLES, MANAGER_ROLES, OWNER_ONLY, require_role
from apps.members.models import (
    Announcement,
    GymPhoto,
    Member,
    MemberDeal,
    MemberGoal,
    MemberPhoto,
    PaymentNotice,
    PhoneChangeRequest,
    PhotoChangeRequest,
    PlatformDeal,
    PlatformDealChoice,
    PortalSettings,
    Reward,
    RewardKind,
    SelfCheckIn,
    SupportKind,
    SupportMessage,
    new_card_code,
)
from apps.members.services import InvalidDetails, is_under_18
from apps.people.phones import InvalidPhoneNumber, normalize_phone

MAX_PHOTO_UPLOAD = 8 * 1024 * 1024
MAX_OPEN_GOALS = 10
MAX_MESSAGES_A_DAY = 5
PHOTO_SIDE = 480


def settings_for(gym: Gym) -> PortalSettings:
    """This gym's settings. A gym that has never touched them gets the starting values."""
    row, _ = PortalSettings.objects.get_or_create(gym=gym)
    return row


def _percent(value, field: str) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise InvalidDetails(field, "not_a_number") from None
    if not 0 <= number <= 100:
        raise InvalidDetails(field, "out_of_range")
    return number


# Short addresses that would clash with pages of the application.
RESERVED_SLUGS = frozenset(
    "admin platform accounts gym card api static media join joined g www app help "
    "login logout support gymos".split()
)
_SLUG = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")


def _save_site_slug(gym: Gym, value) -> None:
    """The gym's short address: 3 to 40 letters, digits and single hyphens, one gym each."""
    slug = str(value or "").strip().lower()
    if slug:
        if not 3 <= len(slug) <= 40 or not _SLUG.fullmatch(slug):
            raise InvalidDetails("site_slug", "invalid")
        if slug in RESERVED_SLUGS:
            raise InvalidDetails("site_slug", "reserved")
        if Gym.objects.filter(site_slug=slug).exclude(pk=gym.pk).exists():
            raise InvalidDetails("site_slug", "taken")
    gym.site_slug = slug or None
    gym.save(update_fields=["site_slug"])


def sync_public_listing(gym: Gym, row: PortalSettings) -> None:
    """Keep the "find a gym" list in step with the public page: on means listed, off means not."""
    if row.site_on and gym.site_slug:
        PublicListing.objects.update_or_create(
            gym=gym,
            defaults={
                "name": gym.name,
                "site_slug": gym.site_slug,
                "district": row.district,
                "street_address": row.street_address,
                "latitude": row.gym_latitude,
                "longitude": row.gym_longitude,
            },
        )
    else:
        PublicListing.objects.filter(gym=gym).delete()


def site_gym(slug: str) -> Gym | None:
    """The gym whose public page this is, if it has one and it is switched on."""
    gym = Gym.objects.filter(site_slug=(slug or "").lower(), is_active=True).first()
    if gym is None:
        return None
    tenant_db.set_current_gym(gym.pk)  # the page's settings are this gym's own rows
    return gym if settings_for(gym).site_on else None


def _coordinate(value, field: str, limit: int):
    text = str(value or "").strip()
    if not text:
        return None
    try:
        number = Decimal(text)
    except InvalidOperation:
        raise InvalidDetails(field, "not_a_number") from None
    if abs(number) > limit:
        raise InvalidDetails(field, "out_of_range")
    return round(number, 6)


@transaction.atomic
def update_settings(*, by: StaffAssignment, **given) -> PortalSettings:
    """
    Change the gym's settings. Owner only. Pass only what changes.

    Reception scanning a member always works. `card_scan_on` and
    `tablet_scan_on` say whether members may also check themselves in by
    scanning the printed card or the door tablet.

    Raises InvalidDetails(field, reason) for a wrong value.
    """
    require_role(by, OWNER_ONLY)
    row = settings_for(by.gym)
    changed = []

    # The older single choice still works: it sets the two switches.
    if "self_check_in" in given:
        way = given["self_check_in"]
        if way not in SelfCheckIn.values:
            raise InvalidDetails("self_check_in", "invalid")
        given.setdefault("card_scan_on", way == SelfCheckIn.CARD)
        given.setdefault("tablet_scan_on", way == SelfCheckIn.TABLET)
    for field in ("location_check", "photos_on", "card_scan_on", "tablet_scan_on"):
        if field in given:
            setattr(row, field, bool(given[field]))
            changed.append(field)
    for field in ("referral_percent", "streak_reward_percent", "friend_percent"):
        if field in given:
            setattr(row, field, _percent(given[field], field))
            changed.append(field)
    if "streak_visits_per_week" in given:
        number = _percent(given["streak_visits_per_week"], "streak_visits_per_week")
        if not 1 <= number <= 7:
            raise InvalidDetails("streak_visits_per_week", "out_of_range")
        row.streak_visits_per_week = number
        changed.append("streak_visits_per_week")
    if "streak_reward_weeks" in given:
        number = _percent(given["streak_reward_weeks"], "streak_reward_weeks")
        if number < 1:
            raise InvalidDetails("streak_reward_weeks", "out_of_range")
        row.streak_reward_weeks = number
        changed.append("streak_reward_weeks")
    for field, size in (("contact_phone", 16), ("opening_hours", 200), ("momo_code", 60)):
        if field in given:
            setattr(row, field, " ".join(str(given[field] or "").split())[:size])
            changed.append(field)
    for field in ("momo_dial", "airtel_dial"):
        if field in given:
            dial = "".join(str(given[field] or "").split())
            if dial and not re.fullmatch(r"[0-9*#{}amount]+", dial):
                raise InvalidDetails(field, "invalid")
            if "{" in dial and dial.count("{amount}") != dial.count("{"):
                raise InvalidDetails(field, "invalid")
            setattr(row, field, dial[:60])
            changed.append(field)
    for field, size in (("about_text", 500), ("street_address", 200)):
        if field in given:
            setattr(row, field, " ".join(str(given[field] or "").split())[:size])
            changed.append(field)
    if "district" in given:
        district = str(given["district"] or "").strip()
        if district and district not in DISTRICTS:
            raise InvalidDetails("district", "invalid")
        row.district = district
        changed.append("district")
    if "site_on" in given:
        row.site_on = bool(given["site_on"])
        changed.append("site_on")
    if "site_slug" in given:
        _save_site_slug(by.gym, given["site_slug"])
        audit.record(
            action="gym.site_address_saved",
            summary=f"The public page address was set to {by.gym.site_slug or 'nothing'}",
            gym=by.gym,
            actor=by.person,
        )
    if row.site_on and not by.gym.site_slug:
        raise InvalidDetails("site_slug", "needed_to_switch_on")
    if "terms_text" in given:
        row.terms_text = str(given["terms_text"] or "").strip()[:8000]
        changed.append("terms_text")
    if "radius_metres" in given:
        try:
            metres = int(given["radius_metres"])
        except (TypeError, ValueError):
            raise InvalidDetails("radius_metres", "not_a_number") from None
        if not 50 <= metres <= 2000:
            raise InvalidDetails("radius_metres", "out_of_range")
        row.radius_metres = metres
        changed.append("radius_metres")
    if "gym_latitude" in given:
        row.gym_latitude = _coordinate(given["gym_latitude"], "gym_latitude", 90)
        changed.append("gym_latitude")
    if "gym_longitude" in given:
        row.gym_longitude = _coordinate(given["gym_longitude"], "gym_longitude", 180)
        changed.append("gym_longitude")
    if (row.gym_latitude is None) != (row.gym_longitude is None):
        raise InvalidDetails("gym_latitude", "both_needed")

    row.updated_by = by.person
    row.save(update_fields=[*changed, "updated_by", "updated_at"])
    if {"site_on", "site_slug", "district", "street_address", "gym_latitude", "gym_longitude"} & (
        set(changed) | set(given)
    ):
        sync_public_listing(by.gym, row)
    audit.record(
        action="portal.settings_changed",
        summary="Settings for the members' app were changed: " + ", ".join(changed),
        gym=by.gym,
        actor=by.person,
        target=row,
    )
    return row


@transaction.atomic
def new_print_code(*, by: StaffAssignment) -> PortalSettings:
    """Make every printed check-in card stop working. Owner only: print a new one after."""
    require_role(by, OWNER_ONLY)
    row = settings_for(by.gym)
    row.card_code = new_card_code()
    row.updated_by = by.person
    row.save(update_fields=["card_code", "updated_by", "updated_at"])
    audit.record(
        action="portal.card_code_renewed",
        summary="The printed check-in cards were replaced; old ones no longer work",
        gym=by.gym,
        actor=by.person,
        target=row,
    )
    return row


# --- The member's photo ------------------------------------------------------


def _shrink(data: bytes) -> bytes:
    """A small, square-ish JPEG of the picture, or InvalidDetails if it is not a picture."""
    from PIL import Image, ImageOps, UnidentifiedImageError

    if not data or len(data) > MAX_PHOTO_UPLOAD:
        raise InvalidDetails("photo", "too_big" if data else "required")
    try:
        picture = Image.open(io.BytesIO(data))
        picture = ImageOps.exif_transpose(picture).convert("RGB")
    except (UnidentifiedImageError, OSError, ValueError):
        raise InvalidDetails("photo", "not_a_picture") from None
    picture = ImageOps.fit(picture, (PHOTO_SIDE, PHOTO_SIDE), method=Image.LANCZOS)
    out = io.BytesIO()
    picture.save(out, "JPEG", quality=82, optimize=True)  # strips location and camera details
    return out.getvalue()


@transaction.atomic
def save_photo(*, by: StaffAssignment, member: Member, data: bytes) -> MemberPhoto:
    """Keep this as the member's photo, replacing the old one. Front-desk roles."""
    require_role(by, FRONT_DESK_ROLES)
    if member.gym_id != by.gym_id:
        raise PermissionDenied("That member belongs to a different gym.")
    jpeg = _shrink(data)
    photo, created = MemberPhoto.objects.update_or_create(
        gym=by.gym, member=member, defaults={"content": jpeg, "taken_by": by.person}
    )
    audit.record(
        action="member.photo_saved" if created else "member.photo_replaced",
        summary=f"A photo of {member.full_name} was {'saved' if created else 'replaced'}",
        gym=by.gym,
        actor=by.person,
        target=member,
    )
    return photo


def _shrink_wide(data: bytes) -> bytes:
    """A wide JPEG for the Invite page, or InvalidDetails if it is not a picture."""
    from PIL import Image, ImageOps, UnidentifiedImageError

    if not data or len(data) > MAX_PHOTO_UPLOAD:
        raise InvalidDetails("photo", "too_big" if data else "required")
    try:
        picture = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert("RGB")
    except (UnidentifiedImageError, OSError, ValueError):
        raise InvalidDetails("photo", "not_a_picture") from None
    picture = ImageOps.fit(picture, (960, 540), method=Image.LANCZOS)
    out = io.BytesIO()
    picture.save(out, "JPEG", quality=82, optimize=True)
    return out.getvalue()


def save_invite_photo(*, by: StaffAssignment, data: bytes) -> None:
    """The picture members see on the Invite page. Owner only."""
    require_role(by, OWNER_ONLY)
    row = settings_for(by.gym)
    row.invite_photo = _shrink_wide(data)
    row.updated_by = by.person
    row.save(update_fields=["invite_photo", "updated_by", "updated_at"])
    audit.record(
        action="gym.invite_photo_saved",
        summary="The picture on the members' Invite page was changed",
        gym=by.gym,
        actor=by.person,
    )


def invite_photo_of(gym: Gym) -> bytes | None:
    row = settings_for(gym)
    return bytes(row.invite_photo) if row.invite_photo else None


# --- How the gym looks (brand settings, decision 0043) -------------------------

DEFAULT_BRAND_COLOUR = "#1757f0"  # the product blue (decision 0054)
MAX_GYM_PHOTOS = 5
LOGO_SIDE = 320
# White text on the colour must be readable: contrast of at least 4.5 to 1.
MIN_CONTRAST_WITH_WHITE = 4.5
_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


def _luminance(hex_colour: str) -> float:
    def channel(index):
        value = int(hex_colour[1 + 2 * index : 3 + 2 * index], 16) / 255
        return value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4

    return 0.2126 * channel(0) + 0.7152 * channel(1) + 0.0722 * channel(2)


def contrast_with_white(hex_colour: str) -> float:
    return 1.05 / (_luminance(hex_colour) + 0.05)


def _lighter(hex_colour: str, share: float = 0.22) -> str:
    """The colour mixed a little towards white, for the soft corner of a gradient."""
    parts = [int(hex_colour[1 + 2 * i : 3 + 2 * i], 16) for i in range(3)]
    return "#" + "".join(f"{round(c + (255 - c) * share):02x}" for c in parts)


@dataclass(frozen=True)
class Brand:
    colour: str
    colour_2: str
    has_logo: bool
    photos: list  # public ids, cover first
    is_default: bool


def brand_for(gym: Gym) -> Brand:
    row = settings_for(gym)
    colour = (row.brand_colour or "").lower() or DEFAULT_BRAND_COLOUR
    return Brand(
        colour=colour,
        colour_2=_lighter(colour),
        has_logo=row.logo is not None,
        photos=[str(p.public_id) for p in GymPhoto.objects.for_gym(gym)],
        is_default=not row.brand_colour,
    )


def save_brand_colour(*, by: StaffAssignment, colour: str) -> None:
    """The gym's colour. Owner only. Empty puts the starting colour back."""
    require_role(by, OWNER_ONLY)
    colour = (colour or "").strip().lower()
    if colour and not _HEX.match(colour):
        raise InvalidDetails("brand_colour", "invalid")
    if colour and contrast_with_white(colour) < MIN_CONTRAST_WITH_WHITE:
        raise InvalidDetails("brand_colour", "too_light")
    row = settings_for(by.gym)
    row.brand_colour = colour
    row.updated_by = by.person
    row.save(update_fields=["brand_colour", "updated_by", "updated_at"])
    audit.record(
        action="gym.brand_colour_saved",
        summary=f"The gym's colour was set to {colour or 'the starting colour'}",
        gym=by.gym,
        actor=by.person,
    )


def _shrink_logo(data: bytes) -> bytes:
    """A small PNG (keeps see-through backgrounds), or InvalidDetails if it is not a picture."""
    from PIL import Image, ImageOps, UnidentifiedImageError

    if not data or len(data) > MAX_PHOTO_UPLOAD:
        raise InvalidDetails("logo", "too_big" if data else "required")
    try:
        picture = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert("RGBA")
    except (UnidentifiedImageError, OSError, ValueError):
        raise InvalidDetails("logo", "not_a_picture") from None
    picture.thumbnail((LOGO_SIDE, LOGO_SIDE), Image.LANCZOS)
    out = io.BytesIO()
    picture.save(out, "PNG")
    return out.getvalue()


def save_logo(*, by: StaffAssignment, data: bytes) -> None:
    require_role(by, OWNER_ONLY)
    row = settings_for(by.gym)
    row.logo = _shrink_logo(data)
    row.updated_by = by.person
    row.save(update_fields=["logo", "updated_by", "updated_at"])
    audit.record(
        action="gym.logo_saved", summary="The gym's logo was changed", gym=by.gym, actor=by.person
    )


def remove_logo(*, by: StaffAssignment) -> None:
    require_role(by, OWNER_ONLY)
    row = settings_for(by.gym)
    if row.logo is not None:
        row.logo = None
        row.updated_by = by.person
        row.save(update_fields=["logo", "updated_by", "updated_at"])
        audit.record(
            action="gym.logo_removed",
            summary="The gym's logo was removed",
            gym=by.gym,
            actor=by.person,
        )


def logo_of(gym: Gym) -> bytes | None:
    row = settings_for(gym)
    return bytes(row.logo) if row.logo else None


def add_gym_photo(*, by: StaffAssignment, data: bytes) -> GymPhoto:
    """One more of the gym's own photos, up to five. Owner only. The first is the cover."""
    require_role(by, OWNER_ONLY)
    if GymPhoto.objects.for_gym(by.gym).count() >= MAX_GYM_PHOTOS:
        raise InvalidDetails("photo", "too_many")
    photo = GymPhoto.objects.create(gym=by.gym, content=_shrink_wide(data), uploaded_by=by.person)
    audit.record(
        action="gym.photo_added",
        summary="A photo of the gym was added to the joining page",
        gym=by.gym,
        actor=by.person,
    )
    return photo


def remove_gym_photo(*, by: StaffAssignment, public_id) -> None:
    require_role(by, OWNER_ONLY)
    photo = GymPhoto.objects.for_gym(by.gym).filter(public_id=public_id).first()
    if photo is None:
        raise InvalidDetails("photo", "unknown")
    photo.delete()
    audit.record(
        action="gym.photo_removed",
        summary="A photo of the gym was removed from the joining page",
        gym=by.gym,
        actor=by.person,
    )


def gym_photo_bytes(gym: Gym, public_id) -> bytes | None:
    photo = GymPhoto.objects.for_gym(gym).filter(public_id=public_id).first()
    return bytes(photo.content) if photo else None


# --- Partner deals for members (decision 0043) ---------------------------------


def _clean_line(value, field, longest, required=True) -> str:
    value = " ".join((value or "").split())
    if required and not value:
        raise InvalidDetails(field, "required")
    if len(value) > longest:
        raise InvalidDetails(field, "too_long")
    return value


def create_deal(
    *,
    by: StaffAssignment,
    partner: str,
    title: str,
    details: str = "",
    code: str = "",
    valid_until=None,
) -> MemberDeal:
    """Write down a deal a partner gives members. Owner only (the gym agrees it)."""
    require_role(by, OWNER_ONLY)
    if valid_until is not None and valid_until < timezone.localdate():
        raise InvalidDetails("valid_until", "in_the_past")
    deal = MemberDeal.objects.create(
        gym=by.gym,
        partner=_clean_line(partner, "partner", 80),
        title=_clean_line(title, "title", 100),
        details=_clean_line(details, "details", 300, required=False),
        code=_clean_line(code, "code", 30, required=False),
        valid_until=valid_until,
        created_by=by.person,
    )
    audit.record(
        action="deal.created",
        summary=f"Member deal from {deal.partner}: {deal.title}",
        gym=by.gym,
        actor=by.person,
        target=deal,
    )
    return deal


def stop_deal(*, by: StaffAssignment, public_id) -> None:
    require_role(by, OWNER_ONLY)
    deal = MemberDeal.objects.for_gym(by.gym).filter(public_id=public_id).first()
    if deal is None:
        raise InvalidDetails("deal", "unknown")
    if deal.stopped_at is None:
        deal.stopped_at = timezone.now()
        deal.save(update_fields=["stopped_at"])
        audit.record(
            action="deal.stopped",
            summary=f"Member deal from {deal.partner} was stopped: {deal.title}",
            gym=by.gym,
            actor=by.person,
            target=deal,
        )


def _live_deals(gym: Gym):
    today = timezone.localdate()
    return (
        MemberDeal.objects.for_gym(gym)
        .filter(stopped_at__isnull=True)
        .filter(models.Q(valid_until__isnull=True) | models.Q(valid_until__gte=today))
    )


def deals_for_owner(gym: Gym):
    return list(_live_deals(gym))


# --- Deals the platform negotiates, which each gym joins or declines (0053) ----


def _live_platform_deals():
    today = timezone.localdate()
    return PlatformDeal.objects.filter(stopped_at__isnull=True).filter(
        models.Q(valid_until__isnull=True) | models.Q(valid_until__gte=today)
    )


def platform_deal_answers(gym: Gym) -> dict[int, bool]:
    """{deal id: joined?} from the gym's latest answer to each deal."""
    answers = {}
    for choice in PlatformDealChoice.objects.for_gym(gym).order_by("decided_at", "id"):
        answers[choice.deal_id] = choice.joined
    return answers


def platform_deals_for_owner(gym: Gym) -> list:
    """Every live platform deal, each with `.answer`: True, False or None (not answered)."""
    answers = platform_deal_answers(gym)
    deals = list(_live_platform_deals())
    for deal in deals:
        deal.answer = answers.get(deal.id)
    return deals


def answer_platform_deal(*, by: StaffAssignment, public_id, join: bool) -> PlatformDealChoice:
    """The owner joins or declines a platform deal for the gym's members."""
    require_role(by, OWNER_ONLY)
    deal = _live_platform_deals().filter(public_id=public_id).first()
    if deal is None:
        raise InvalidDetails("deal", "unknown")
    choice = PlatformDealChoice.objects.create(
        gym=by.gym, deal=deal, joined=join, decided_by=by.person
    )
    audit.record(
        action="deal.platform_joined" if join else "deal.platform_declined",
        summary=f"Platform deal from {deal.partner} {'joined' if join else 'declined'}",
        gym=by.gym,
        actor=by.person,
        target=deal,
    )
    return choice


def _require_platform(user) -> None:
    if not (user and user.is_authenticated and user.is_active and user.is_staff):
        raise PermissionDenied("Only the platform team can do this.")


def create_platform_deal(
    *, user, partner: str, title: str, details: str = "", code: str = "", valid_until=None
) -> PlatformDeal:
    _require_platform(user)
    if valid_until is not None and valid_until < timezone.localdate():
        raise InvalidDetails("valid_until", "in_the_past")
    return PlatformDeal.objects.create(
        partner=_clean_line(partner, "partner", 80),
        title=_clean_line(title, "title", 100),
        details=_clean_line(details, "details", 300, required=False),
        code=_clean_line(code, "code", 30, required=False),
        valid_until=valid_until,
        created_by=user.person,
    )


def stop_platform_deal(*, user, deal: PlatformDeal) -> None:
    _require_platform(user)
    if deal.stopped_at is None:
        deal.stopped_at = timezone.now()
        deal.save(update_fields=["stopped_at"])


def platform_deal_counts() -> dict[int, tuple[int, int]]:
    """For the platform page: {deal id: (gyms joined, gyms declined)}, latest answers."""
    latest = {}
    for choice in PlatformDealChoice.objects.order_by("decided_at", "id"):
        latest[(choice.deal_id, choice.gym_id)] = choice.joined
    counts = {}
    for (deal_id, _gym), joined in latest.items():
        yes, no = counts.get(deal_id, (0, 0))
        counts[deal_id] = (yes + 1, no) if joined else (yes, no + 1)
    return counts


def deals_for_member(member: Member) -> list:
    """
    The partner deals this member may see: none unless they have a membership
    that is valid today. Being on the list is a reason to be a member, so the
    check is here, not in the template.
    """
    # Imported here because services.py already imports this file's neighbours.
    from apps.members import services

    if services.current_membership(member) is None:
        return []
    answers = platform_deal_answers(member.gym)
    joined = [d for d in _live_platform_deals() if answers.get(d.id)]
    for deal in joined:
        deal.from_platform = True
    return list(_live_deals(member.gym)) + joined


def photo_of(member: Member) -> bytes | None:
    row = MemberPhoto.objects.filter(gym=member.gym, member=member).first()
    return bytes(row.content) if row else None


def members_with_photos(gym: Gym, member_ids) -> set[int]:
    return set(
        MemberPhoto.objects.filter(gym=gym, member_id__in=list(member_ids)).values_list(
            "member_id", flat=True
        )
    )


# --- Invite a friend, and rewards ---------------------------------------------
#
# A reward is a percentage off one month of membership. It is written once when
# it is earned (with the percentage the gym gave that day) and spent once, on
# an invoice. Settings only change what is earned from then on.

CODE_LETTERS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O or 1/I to misread


def referral_code_for(member: Member) -> str:
    """This member's invite code, made the first time it is needed."""
    if member.referral_code:
        return member.referral_code
    import secrets

    for _attempt in range(20):
        code = "".join(secrets.choice(CODE_LETTERS) for _ in range(6))
        if not Member.objects.filter(gym=member.gym, referral_code=code).exists():
            member.referral_code = code
            member.save(update_fields=["referral_code"])
            return code
    raise RuntimeError("Could not make a unique invite code")  # vanishingly unlikely


def member_for_code(gym: Gym, code: str) -> Member | None:
    code = (code or "").strip().upper()
    if len(code) != 6:
        return None
    return Member.objects.filter(gym=gym, referral_code=code).first()


def invited_friends(member: Member):
    """The members this member invited, newest first, each with whether it earned them a reward."""
    friends = list(Member.objects.filter(gym=member.gym, invited_by=member).order_by("-joined_on"))
    rewards = {
        r.invited_id: r
        for r in Reward.objects.filter(gym=member.gym, member=member, kind=RewardKind.INVITE)
    }
    for friend in friends:
        friend.reward = rewards.get(friend.pk)
    return friends


def earn_invite_reward(*, invited: Member) -> Reward | None:
    """
    The friend has just paid for a full month. If somebody invited them and the
    gym runs the offer, that somebody earns the discount, once.
    """
    inviter = invited.invited_by
    if inviter is None or inviter.gym_id != invited.gym_id:
        return None
    percent = settings_for(invited.gym).referral_percent
    if percent <= 0:
        return None
    reward, _ = Reward.objects.get_or_create(
        gym=invited.gym,
        kind=RewardKind.INVITE,
        invited=invited,
        defaults={"member": inviter, "percent": percent},
    )
    return reward


def give_welcome_discount(*, member: Member) -> Reward | None:
    """
    A member who was invited gets the welcome discount on their first month, once.
    The percentage is the gym's on the day they join. Zero means none.
    """
    if member.invited_by_id is None:
        return None
    percent = settings_for(member.gym).friend_percent
    if percent <= 0:
        return None
    reward, _ = Reward.objects.get_or_create(
        gym=member.gym, member=member, kind=RewardKind.FRIEND, defaults={"percent": percent}
    )
    return reward


def earn_streak_reward(*, member: Member, streak) -> Reward | None:
    """Give the streak reward if this streak has just reached the gym's number of weeks."""
    rules = settings_for(member.gym)
    if rules.streak_reward_percent <= 0 or streak.began is None:
        return None
    if streak.weeks < rules.streak_reward_weeks:
        return None
    milestone = (streak.weeks // rules.streak_reward_weeks) * rules.streak_reward_weeks
    reward, _ = Reward.objects.get_or_create(
        gym=member.gym,
        member=member,
        kind=RewardKind.STREAK,
        streak_weeks=milestone,
        streak_began=streak.began,
        defaults={"percent": rules.streak_reward_percent},
    )
    return reward


def unused_rewards(member: Member):
    return Reward.objects.filter(gym=member.gym, member=member, used_on__isnull=True)


def best_unused_reward(member: Member) -> Reward | None:
    """The reward worth most. Only one is used per sale."""
    return unused_rewards(member).order_by("-percent", "earned_on", "id").first()


def discount_for(reward: Reward | None, *, price_rwf: int, months: int) -> int:
    """
    What the reward takes off a sale: its percentage of ONE month's price.
    A longer package gets the discount on one month's share of it only.
    """
    if reward is None or months < 1:
        return 0
    one_month = price_rwf // months
    return one_month * reward.percent // 100


# --- Goals ----------------------------------------------------------------------


def goals_of(member: Member):
    return MemberGoal.objects.filter(gym=member.gym, member=member, removed_at__isnull=True)


def _goal(member: Member, public_id) -> MemberGoal:
    goal = goals_of(member).filter(pk=public_id).first()
    if goal is None:
        raise InvalidDetails("goal", "unknown")
    return goal


def _goal_text(text) -> str:
    text = " ".join((text or "").split())
    if not text:
        raise InvalidDetails("text", "required")
    return text[:200]


def add_goal(*, member: Member, text: str, target_date=None) -> MemberGoal:
    if goals_of(member).filter(completed_at__isnull=True).count() >= MAX_OPEN_GOALS:
        raise InvalidDetails("text", "too_many")
    return MemberGoal.objects.create(
        gym=member.gym, member=member, text=_goal_text(text), target_date=target_date
    )


def update_goal(*, member: Member, goal_id, text: str, target_date=None) -> MemberGoal:
    goal = _goal(member, goal_id)
    goal.text, goal.target_date = _goal_text(text), target_date
    goal.save(update_fields=["text", "target_date"])
    return goal


def complete_goal(*, member: Member, goal_id) -> MemberGoal:
    goal = _goal(member, goal_id)
    if goal.completed_at is None:
        goal.completed_at = timezone.now()
        goal.save(update_fields=["completed_at"])
    return goal


def remove_goal(*, member: Member, goal_id) -> None:
    goal = _goal(member, goal_id)
    goal.removed_at = timezone.now()
    goal.save(update_fields=["removed_at"])


# --- The member's own details -------------------------------------------------------


@transaction.atomic
def set_own_offers(*, member: Member, wanted: bool) -> Member:
    """
    The member's own choice: birthday greetings and offers, yes or no. Only
    they change it, from their app; it is never part of joining.
    """
    if member.wants_offers != wanted:
        member.wants_offers = wanted
        member.save(update_fields=["wants_offers"])
    return member


def update_own_details(
    *,
    member: Member,
    gender="",
    date_of_birth=None,
    emergency_name="",
    emergency_phone="",
    parent_consent=None,
) -> Member:
    """
    What a member may change about themselves. Their name and phone are the gym's to
    change. parent_consent (the parent's tick, for somebody under 18) is only
    changed when it is given.
    """
    from apps.members.services import MemberDetails, _clean_member, is_under_18

    values = _clean_member(
        member.gym,
        MemberDetails(
            full_name=member.full_name,
            gender=gender,
            date_of_birth=date_of_birth,
            emergency_contact_name=emergency_name,
            emergency_contact_phone=emergency_phone,
            branch=member.branch,
        ),
    )
    for field in ("gender", "date_of_birth", "emergency_contact_name", "emergency_contact_phone"):
        setattr(member, field, values[field])
    fields = ["gender", "date_of_birth", "emergency_contact_name", "emergency_contact_phone"]
    if parent_consent is not None:
        member.parent_consent = bool(parent_consent) and is_under_18(member.date_of_birth)
        fields.append("parent_consent")
    member.save(update_fields=[*fields, "updated_at"])
    audit.record(
        action="member.details_changed_by_member",
        summary=f"{member.full_name} updated their own details",
        gym=member.gym,
        actor=None,
        target=member,
    )
    return member


def add_age_and_gender(
    *, member: Member, gender="", date_of_birth=None, parent_consent=False
) -> Member:
    """
    Fill in the age (and gender) a member left out when they joined. Only what
    is given is changed; the emergency contact and everything else stay as
    they were. Used by the reminder shown when booking a class.
    """
    from apps.members.services import MemberDetails, _clean_member

    values = _clean_member(
        member.gym,
        MemberDetails(
            full_name=member.full_name,
            gender=gender or member.gender,
            date_of_birth=date_of_birth or member.date_of_birth,
            branch=member.branch,
        ),
    )
    member.gender = values["gender"]
    member.date_of_birth = values["date_of_birth"]
    update = ["gender", "date_of_birth", "updated_at"]
    if parent_consent:
        # The tick for somebody under 18; it only counts when they really are.
        member.parent_consent = bool(parent_consent) and is_under_18(member.date_of_birth)
        update.append("parent_consent")
    member.save(update_fields=update)
    audit.record(
        action="member.details_changed_by_member",
        summary=f"{member.full_name} added their age",
        gym=member.gym,
        actor=None,
        target=member,
    )
    return member


# --- Messages from the member to the desk --------------------------------------------


def _too_many_today(model, member: Member, limit: int) -> bool:
    since = timezone.now() - timedelta(days=1)
    return (
        model.objects.filter(gym=member.gym, member=member, created_at__gte=since).count() >= limit
    )


def send_support(*, member: Member, kind: str, text: str) -> SupportMessage:
    if kind not in SupportKind.values:
        raise InvalidDetails("kind", "invalid")
    text = " ".join((text or "").split())[:1000]
    if len(text) < 3:
        raise InvalidDetails("text", "required")
    if _too_many_today(SupportMessage, member, MAX_MESSAGES_A_DAY):
        raise InvalidDetails("text", "too_many")
    return SupportMessage.objects.create(gym=member.gym, member=member, kind=kind, text=text)


def notice_payment(*, member: Member, amount_rwf, method: str) -> PaymentNotice:
    try:
        amount = int(amount_rwf)
    except (TypeError, ValueError):
        raise InvalidDetails("amount_rwf", "not_a_number") from None
    if not 100 <= amount <= 5_000_000:
        raise InvalidDetails("amount_rwf", "out_of_range")
    if method not in ("mtn", "airtel"):
        raise InvalidDetails("method", "invalid")
    if _too_many_today(PaymentNotice, member, MAX_MESSAGES_A_DAY):
        raise InvalidDetails("amount_rwf", "too_many")
    return PaymentNotice.objects.create(
        gym=member.gym, member=member, amount_rwf=amount, method=method
    )


def request_phone_change(*, member: Member, new_phone: str) -> PhoneChangeRequest:
    try:
        phone = normalize_phone(new_phone)
    except InvalidPhoneNumber:
        raise InvalidDetails("phone", "invalid") from None
    if phone == member.person.phone:
        raise InvalidDetails("phone", "same")
    PhoneChangeRequest.objects.filter(
        gym=member.gym, member=member, handled_at__isnull=True
    ).update(handled_at=timezone.now())  # a newer request replaces the one still waiting
    return PhoneChangeRequest.objects.create(gym=member.gym, member=member, new_phone=phone)


def request_photo_change(*, member: Member, data: bytes) -> PhotoChangeRequest:
    """The member sends a photo of themselves; the desk checks it is them before it is used."""
    if not data:
        raise InvalidDetails("photo", "empty")
    try:
        jpeg = _shrink(data)
    except Exception as error:  # Pillow raises several kinds for a file that is not a picture
        raise InvalidDetails("photo", "not_a_picture") from error
    PhotoChangeRequest.objects.filter(
        gym=member.gym, member=member, handled_at__isnull=True
    ).update(handled_at=timezone.now())  # a newer photo replaces the one still waiting
    return PhotoChangeRequest.objects.create(gym=member.gym, member=member, content=jpeg)


def waiting_photo(member: Member) -> PhotoChangeRequest | None:
    return PhotoChangeRequest.objects.filter(
        gym=member.gym, member=member, handled_at__isnull=True
    ).first()


def answer_photo_change(*, by: StaffAssignment, request: PhotoChangeRequest, accept: bool) -> None:
    """The desk saw the member: use the new photo, or turn it down."""
    require_role(by, FRONT_DESK_ROLES)
    if accept:
        save_photo(by=by, member=request.member, data=bytes(request.content))
    _handle(by, request, done=accept)


def photo_request_bytes(gym: Gym, public_id) -> bytes | None:
    row = PhotoChangeRequest.objects.filter(gym=gym, public_id=public_id).first()
    return bytes(row.content) if row else None


# --- What the desk does with them ------------------------------------------------------


def open_requests(gym: Gym) -> dict:
    """Everything members have sent that nobody has answered yet."""
    waiting = {"handled_at__isnull": True}
    return {
        "messages": list(
            SupportMessage.objects.filter(gym=gym, **waiting).select_related("member")
        ),
        "payments": list(PaymentNotice.objects.filter(gym=gym, **waiting).select_related("member")),
        "phones": list(
            PhoneChangeRequest.objects.filter(gym=gym, **waiting).select_related("member__person")
        ),
        "photos": list(
            PhotoChangeRequest.objects.filter(gym=gym, **waiting)
            .select_related("member")
            .defer("content")
        ),
    }


def _handle(by: StaffAssignment, row, **extra):
    require_role(by, FRONT_DESK_ROLES)
    if row.gym_id != by.gym_id:
        raise PermissionDenied("That belongs to a different gym.")
    if row.handled_at is not None:
        raise InvalidDetails("request", "already_handled")
    row.handled_at, row.handled_by = timezone.now(), by.person
    for field, value in extra.items():
        setattr(row, field, value)
    row.save(update_fields=["handled_at", "handled_by", *extra])


@transaction.atomic
def finish_message(*, by: StaffAssignment, message: SupportMessage) -> None:
    _handle(by, message)


@transaction.atomic
def finish_payment_notice(*, by: StaffAssignment, notice: PaymentNotice) -> None:
    _handle(by, notice)


@transaction.atomic
def answer_phone_change(*, by: StaffAssignment, request: PhoneChangeRequest, accept: bool) -> None:
    """Change the member's phone to the one they asked for, or turn the request down."""
    require_role(by, FRONT_DESK_ROLES)
    if accept:
        from apps.members.services import change_member_phone

        change_member_phone(by=by, member=request.member, new_phone=request.new_phone)
    _handle(by, request, done=accept)


# --- Announcements ---------------------------------------------------------------------


def announcements(gym: Gym, limit: int = 5):
    return Announcement.objects.filter(gym=gym, removed_at__isnull=True)[:limit]


@transaction.atomic
def post_announcement(*, by: StaffAssignment, text: str) -> Announcement:
    require_role(by, MANAGER_ROLES)
    text = " ".join((text or "").split())[:300]
    if not text:
        raise InvalidDetails("text", "required")
    note = Announcement.objects.create(gym=by.gym, text=text, created_by=by.person)
    audit.record(
        action="announcement.posted",
        summary="An announcement was posted for members",
        gym=by.gym,
        actor=by.person,
        target=note,
    )
    return note


@transaction.atomic
def remove_announcement(*, by: StaffAssignment, announcement: Announcement) -> None:
    require_role(by, MANAGER_ROLES)
    if announcement.gym_id != by.gym_id:
        raise PermissionDenied("That belongs to a different gym.")
    announcement.removed_at = timezone.now()
    announcement.save(update_fields=["removed_at"])


def pay_code(dial: str, amount_rwf: int) -> dict | None:
    """
    The gym's own mobile money string with the amount filled in, to copy, and
    a phone link that opens the dialler with it (Android; iPhones do not let a
    web page dial codes with * or #, so they copy it). None when the gym has
    not given one.
    """
    if not dial:
        return None
    from urllib.parse import quote

    text = dial.replace("{amount}", str(int(amount_rwf)))
    return {"text": text, "link": "tel:" + quote(text, safe="*")}


def terms_for(gym) -> str:
    """The terms a person agrees to when joining: the gym's own, or the default."""
    from apps.members.terms import DEFAULT_TERMS

    return settings_for(gym).terms_text or DEFAULT_TERMS


def dial_link(rules: PortalSettings, amount_rwf: int) -> str:
    """A phone link that opens the dialler with the gym's own payment string, or ''."""
    if not rules.momo_dial:
        return ""
    from urllib.parse import quote

    return "tel:" + quote(rules.momo_dial.replace("{amount}", str(int(amount_rwf))), safe="*")
