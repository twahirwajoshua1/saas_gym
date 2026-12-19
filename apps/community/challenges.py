"""
Challenges, entries, coach verification, "ask a coach to witness" and view counts.

A coach may verify only people who train at a gym where that coach works. That
check is invisible to users: the badge says "Verified by @coach" and nothing
about any gym.
"""

from datetime import date
from decimal import Decimal, InvalidOperation

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone

from apps.audit import services as audit
from apps.community import posts
from apps.community import services as community
from apps.community.models import (
    Post,
    PostKind,
    PostView,
    Profile,
    Unit,
    Verification,
    WitnessRequest,
    WitnessStatus,
)
from apps.gyms.models import Gym, StaffAssignment
from apps.gyms.permissions import MANAGER_ROLES, require_role
from apps.members.services import InvalidDetails

TITLE_MAX = 2000


def _number(text, field="result") -> Decimal:
    try:
        value = Decimal(str(text).strip().replace(",", "."))
    except (InvalidOperation, AttributeError):
        raise InvalidDetails(field, "not_a_number") from None
    if not value.is_finite() or value < 0 or value >= Decimal("1000000000"):
        raise InvalidDetails(field, "out_of_range")
    return value.quantize(Decimal("0.01"))


@transaction.atomic
def create_challenge(
    profile: Profile,
    *,
    topic: str,
    text: str,
    unit: str,
    higher_is_better: bool = True,
    ends_on: date | None = None,
    link_url: str = "",
    photo: bytes | None = None,
) -> Post:
    """Start a challenge: "most push-ups in one minute", measured in a unit."""
    community.require_taking_part(profile)
    if unit not in Unit.values:
        raise InvalidDetails("unit", "invalid")
    if ends_on is not None and ends_on < timezone.localdate():
        raise InvalidDetails("ends_on", "in_the_past")
    if not (text or "").strip():
        raise InvalidDetails("text", "empty")
    return posts._make_post(
        profile,
        kind=PostKind.CHALLENGE,
        topic=topic,
        text=text,
        link_url=link_url,
        photo=photo,
        unit=unit,
        higher_is_better=bool(higher_is_better),
        ends_on=ends_on,
    )


def is_open(challenge: Post, today: date | None = None) -> bool:
    return challenge.ends_on is None or challenge.ends_on >= (today or timezone.localdate())


@transaction.atomic
def enter_challenge(
    profile: Profile,
    challenge: Post,
    *,
    result,
    text: str = "",
    link_url: str = "",
    photo: bytes | None = None,
) -> Post:
    """Post a result for a challenge (with a video link or a picture if you like)."""
    community.require_taking_part(profile)
    if challenge.kind != PostKind.CHALLENGE or not challenge.is_visible:
        raise InvalidDetails("challenge", "gone")
    if not is_open(challenge):
        raise InvalidDetails("challenge", "closed")
    value = _number(result)
    return posts._make_post(
        profile,
        kind=PostKind.ENTRY,
        topic=challenge.topic,
        text=text or "My result",
        link_url=link_url,
        photo=photo,
        challenge=challenge,
        result=value,
    )


def leaderboard(challenge: Post) -> list:
    """
    Entries for a challenge: verified ones first, then the rest, each in order of
    result (highest first, or lowest first when lower is better). A person's
    entries are each listed. Deleted or hidden entries are left out.
    """
    entries = list(
        posts.visible_posts()
        .filter(kind=PostKind.ENTRY, challenge=challenge)
        .select_related("author")
        .prefetch_related("verifications__coach")
    )
    for entry in entries:
        active = [v for v in entry.verifications.all() if v.withdrawn_at is None]
        entry.verified_by = active[0].coach if active else None
    sign = -1 if challenge.higher_is_better else 1
    entries.sort(
        key=lambda e: (e.verified_by is None, sign * e.result, e.created_at),
    )
    return entries


def verified_by(post: Post):
    """The coach profile who verified a post (and has not withdrawn), or None."""
    found = Verification.objects.filter(post=post, withdrawn_at__isnull=True).select_related(
        "coach"
    )
    first = found.first()
    return first.coach if first else None


@transaction.atomic
def verify(coach: Profile, post: Post, *, gym: Gym) -> Verification:
    """
    A coach says they saw this happen. Only a coach, only for a record or an entry,
    and only for somebody who trains at a gym where the coach works.
    """
    if not coach.is_trainer or coach.removed_at is not None:
        raise PermissionDenied("Only coaches can verify.")
    if post.kind not in (PostKind.RECORD, PostKind.ENTRY) or not post.is_visible:
        raise InvalidDetails("post", "cannot_verify")
    if post.author_id == coach.pk:
        raise PermissionDenied("You cannot verify your own post.")
    if not community.shared_gym_ids(coach, post.author):
        raise PermissionDenied("You can verify only people who train where you work.")
    found, _ = Verification.objects.get_or_create(post=post, coach=coach)
    if found.withdrawn_at is not None:
        found.withdrawn_at = None
        found.save(update_fields=["withdrawn_at"])
    WitnessRequest.objects.filter(
        member=post.author, coach=coach, status=WitnessStatus.PENDING
    ).update(status=WitnessStatus.DONE, answered_at=timezone.now())
    audit.record(
        action="community.verified",
        summary=f"@{coach.username} verified a post by @{post.author.username}",
        gym=gym,
        actor=coach.person,
        target=post,
    )
    community.notify(
        post.author,
        "verified",
        f"@{coach.username} verified your post.",
        "post",
        str(post.public_id),
    )
    return found


@transaction.atomic
def withdraw(coach: Profile, post: Post, *, gym: Gym) -> None:
    """A coach takes their verification back."""
    found = Verification.objects.filter(post=post, coach=coach, withdrawn_at__isnull=True).first()
    if found is None:
        raise InvalidDetails("post", "not_verified_by_you")
    found.withdrawn_at = timezone.now()
    found.save(update_fields=["withdrawn_at"])
    audit.record(
        action="community.verification_withdrawn",
        summary=f"@{coach.username} withdrew a verification of @{post.author.username}",
        gym=gym,
        actor=coach.person,
        target=post,
    )


def coaches_for(member: Profile) -> list[Profile]:
    """Coaches the member could ask to witness: those at a gym the member trains at."""
    mine = community.linked_gym_ids(member)
    return list(
        Profile.objects.filter(
            kind="trainer",
            removed_at__isnull=True,
            username__isnull=False,
            gym_links__gym_id__in=mine,
        )
        .distinct()
        .order_by("username")
    )


@transaction.atomic
def request_witness(member: Profile, coach: Profile, post: Post) -> WitnessRequest:
    """ "Come and witness my challenge." No phone call: the coach gets a notification."""
    community.require_taking_part(member)
    if not coach.is_trainer or coach.removed_at is not None:
        raise InvalidDetails("coach", "not_a_coach")
    if not community.shared_gym_ids(member, coach):
        raise InvalidDetails("coach", "not_at_your_gym")
    if post.kind not in (PostKind.CHALLENGE, PostKind.RECORD) or not post.is_visible:
        raise InvalidDetails("post", "cannot_witness")
    found = WitnessRequest.objects.filter(
        member=member, coach=coach, post=post, status=WitnessStatus.PENDING
    ).first()
    if found is not None:
        return found
    found = WitnessRequest.objects.create(member=member, coach=coach, post=post)
    community.notify(
        coach,
        "witness",
        f"@{member.username} asks you to come and witness a challenge.",
        "post",
        str(post.public_id),
    )
    return found


def witness_requests_for(coach: Profile):
    return WitnessRequest.objects.filter(
        coach=coach, status=WitnessStatus.PENDING, post__deleted_at__isnull=True
    ).select_related("member", "post")


@transaction.atomic
def close_witness(coach: Profile, request: WitnessRequest) -> None:
    if request.coach_id != coach.pk:
        raise PermissionDenied("This is not your request.")
    request.status = WitnessStatus.CLOSED
    request.answered_at = timezone.now()
    request.save(update_fields=["status", "answered_at"])


# --- Views of a post and their counts ---


@transaction.atomic
def record_view(profile: Profile, post: Post, event: str) -> None:
    """`opened`, `finished` (played to the end) or `done` (marked done). Once per person."""
    if event not in ("opened", "finished", "done"):
        raise InvalidDetails("event", "invalid")
    if not posts.visible_posts().filter(pk=post.pk).exists():
        raise InvalidDetails("post", "gone")
    view, _ = PostView.objects.get_or_create(profile=profile, post=post)
    if event == "finished" and not view.finished:
        view.finished = True
        view.save(update_fields=["finished"])
    if event == "done" and not view.done:
        view.done = True
        view.save(update_fields=["done"])


def post_figures(post_ids) -> dict:
    """{post id: (opened, finished, done)}. Counts only; nobody's name."""
    rows = (
        PostView.objects.filter(post_id__in=post_ids)
        .values("post_id")
        .annotate(
            opened=Count("id"),
            finished=Count("id", filter=Q(finished=True)),
            done=Count("id", filter=Q(done=True)),
        )
    )
    return {r["post_id"]: (r["opened"], r["finished"], r["done"]) for r in rows}


def figures_for(posts_qs) -> list:
    """Each post with its counts: likes, opened, finished, done. Names never appear."""
    listed = list(posts_qs.annotate(like_count=Count("likes", distinct=True)))
    counts = post_figures([p.pk for p in listed])
    for post in listed:
        post.opened, post.finished, post.done = counts.get(post.pk, (0, 0, 0))
    return listed


def own_figures(profile: Profile) -> list:
    """A coach (or anybody) sees the figures of their own posts."""
    return figures_for(posts.visible_posts().filter(author=profile)[:100])


def gym_trainer_figures(by: StaffAssignment) -> list:
    """Figures of posts made by the coaches who work at this gym. Owner or manager only."""
    require_role(by, MANAGER_ROLES)
    return figures_for(
        posts.visible_posts()
        .filter(author__kind="trainer", author__gym_links__gym=by.gym)
        .distinct()[:200]
    )


def can_verify(coach: Profile, post: Post) -> bool:
    """Would verify() accept this? Used to decide whether to show the button."""
    return (
        coach.is_trainer
        and coach.removed_at is None
        and post.kind in (PostKind.RECORD, PostKind.ENTRY)
        and post.is_visible
        and post.author_id != coach.pk
        and bool(community.shared_gym_ids(coach, post.author))
    )


def forget_old_views(*, older_than_days: int = 365) -> int:
    """Remove the names from view records older than 12 months. The counts stay."""
    from datetime import timedelta

    cutoff = timezone.now() - timedelta(days=older_than_days)
    return PostView.objects.filter(opened_at__lt=cutoff, profile__isnull=False).update(profile=None)
