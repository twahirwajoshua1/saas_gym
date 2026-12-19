"""Posts and the feed: sharing, deleting, liking, following, saving, and what each feed shows."""

from dataclasses import dataclass

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Case, Count, Exists, IntegerField, OuterRef, Q, Value, When
from django.utils import timezone

from apps.audit import services as audit
from apps.community import images
from apps.community import services as community
from apps.community.blocked_words import contains_blocked_word
from apps.community.links import Link, parse_link
from apps.community.models import (
    Follow,
    Like,
    Post,
    PostKind,
    Profile,
    SavedPost,
    Topic,
    Verification,
)
from apps.gyms.models import StaffAssignment
from apps.members.services import InvalidDetails
from apps.modules import services as module_services
from apps.modules.catalog import COMMUNITY

TEXT_MAX = 2000
PAGE_SIZE = 20
# What anybody may share. Challenges, entries and meet-ups have their own functions.
PLAIN_KINDS = (PostKind.TIP, PostKind.TUTORIAL, PostKind.RECORD)
# These topics always carry the health notice.
NOTICE_TOPICS = (Topic.NUTRITION, Topic.HEALTH)

FEEDS = ("all", "following", "gym")


def visible_posts():
    """Posts anybody in the community may see."""
    return Post.objects.filter(
        deleted_at__isnull=True, hidden_at__isnull=True, author__removed_at__isnull=True
    )


def _clean_text(text: str) -> str:
    text = (text or "").replace("\r\n", "\n").strip()
    if len(text) > TEXT_MAX:
        raise InvalidDetails("text", "too_long")
    if contains_blocked_word(text):
        raise InvalidDetails("text", "blocked")
    return text


@transaction.atomic
def create_post(
    profile: Profile,
    *,
    kind: str,
    topic: str,
    text: str = "",
    link_url: str = "",
    photo: bytes | None = None,
) -> Post:
    """Share a tip, a tutorial or a personal record."""
    community.require_taking_part(profile)
    if kind not in PLAIN_KINDS:
        raise InvalidDetails("kind", "invalid")
    return _make_post(profile, kind=kind, topic=topic, text=text, link_url=link_url, photo=photo)


# What the gym itself may share: no personal records.
GYM_KINDS = (PostKind.TIP, PostKind.TUTORIAL)


@transaction.atomic
def create_gym_post(
    *,
    by: StaffAssignment,
    kind: str,
    topic: str,
    text: str = "",
    link_url: str = "",
    photo: bytes | None = None,
) -> Post:
    """
    Share something as the gym. The owner may; so may any staff member the owner
    allowed. The post shows the gym's name; the gym's activity log records who
    actually posted it.
    """
    if not community.may_post_for_gym(by):
        raise PermissionDenied("The owner has not allowed you to post for the gym.")
    if not module_services.is_enabled(by.gym, COMMUNITY):
        raise PermissionDenied("Community is not switched on for this gym.")
    profile = community.gym_profile(by.gym)
    if not community.can_post(profile):
        raise PermissionDenied("The gym cannot post right now.")
    if kind not in GYM_KINDS:
        raise InvalidDetails("kind", "invalid")
    made = _make_post(profile, kind=kind, topic=topic, text=text, link_url=link_url, photo=photo)
    audit.record(
        action="community.gym_post",
        summary=f"{by.person.full_name} posted in the community as the gym",
        gym=by.gym,
        actor=by.person,
        target=made,
    )
    return made


def _make_post(profile, *, kind, topic, text="", link_url="", photo=None, **extra) -> Post:
    if topic not in Topic.values:
        raise InvalidDetails("topic", "invalid")
    text = _clean_text(text)
    link = parse_link(link_url) if (link_url or "").strip() else None
    jpeg = images.clean_photo(photo) if photo else None
    if not (text or link or jpeg):
        raise InvalidDetails("text", "empty")
    return Post.objects.create(
        author=profile,
        kind=kind,
        topic=topic,
        text=text,
        link_url=link.url if link else "",
        link_kind=link.kind if link else "",
        photo=jpeg,
        **extra,
    )


@transaction.atomic
def delete_post(profile: Profile, post: Post) -> Post:
    """The author deletes their own post: the content is wiped, the empty row stays."""
    if post.author_id != profile.pk:
        raise PermissionDenied("Only the author can delete a post.")
    if post.deleted_at is None:
        post.deleted_at = timezone.now()
        post.text, post.link_url, post.link_kind, post.photo = "", "", "", None
        post.save(update_fields=["deleted_at", "text", "link_url", "link_kind", "photo"])
    return post


def link_of(post: Post) -> Link | None:
    """The post's link, ready to show, or None."""
    if not post.link_url:
        return None
    try:
        return parse_link(post.link_url)
    except InvalidDetails:
        return None


def shows_health_notice(post: Post) -> bool:
    return post.topic in NOTICE_TOPICS


def shows_filming_notice(post: Post) -> bool:
    return bool(post.link_url)


# --- Likes, follows, saves --------------------------------------------------------------------


def _get_visible(post_id) -> Post:
    return visible_posts().get(public_id=post_id)


@transaction.atomic
def set_like(profile: Profile, post: Post, on: bool) -> int:
    """Like or unlike. Anybody may, whatever their age. Returns the like count."""
    if not visible_posts().filter(pk=post.pk).exists():
        raise InvalidDetails("post", "gone")
    if on:
        Like.objects.get_or_create(profile=profile, post=post)
    else:
        Like.objects.filter(profile=profile, post=post).delete()
    return Like.objects.filter(post=post).count()


@transaction.atomic
def set_save(profile: Profile, post: Post, on: bool) -> None:
    if not visible_posts().filter(pk=post.pk).exists():
        raise InvalidDetails("post", "gone")
    if on:
        SavedPost.objects.get_or_create(profile=profile, post=post)
    else:
        SavedPost.objects.filter(profile=profile, post=post).delete()


@transaction.atomic
def set_follow(profile: Profile, trainer: Profile, on: bool) -> None:
    """Follow a coach or a gym. Nobody follows themselves."""
    if not trainer.is_official or trainer.removed_at is not None:
        raise InvalidDetails("trainer", "not_a_coach")
    if trainer.pk == profile.pk:
        raise InvalidDetails("trainer", "yourself")
    if on:
        Follow.objects.get_or_create(follower=profile, trainer=trainer)
    else:
        Follow.objects.filter(follower=profile, trainer=trainer).delete()


def is_following(profile: Profile, trainer: Profile) -> bool:
    return Follow.objects.filter(follower=profile, trainer=trainer).exists()


# --- The feeds -----------------------------------------------------------------------------------


@dataclass
class FeedPage:
    posts: list
    page: int
    has_next: bool
    has_previous: bool


def following_ids(profile: Profile) -> set[int]:
    """Profiles whose posts fill the Following feed: coaches I follow, and my crew."""
    ids = set(Follow.objects.filter(follower=profile).values_list("trainer_id", flat=True))
    return ids | community.crew_ids(profile)


def feed(
    profile: Profile, *, which: str = "all", topic: str = "", query: str = "", page: int = 1
) -> FeedPage:
    """
    One page of a feed, newest first. `all` is everybody, `following` is the coaches
    I follow and my crew, `gym` is people linked to a gym I am linked to. Each post
    comes with its like count and whether I liked or saved it.
    """
    if which not in FEEDS:
        raise InvalidDetails("feed", "invalid")
    posts = visible_posts()
    if which == "following":
        posts = posts.filter(author_id__in=following_ids(profile)).annotate(
            upcoming=Case(
                When(kind=PostKind.MEETUP, starts_at__gt=timezone.now(), then=Value(0)),
                default=Value(1),
                output_field=IntegerField(),
            )
        )
        # Meet-ups still to come go first, soonest first; then everything else, newest first.
        posts = posts.order_by("upcoming", "starts_at", "-created_at", "-id")
    elif which == "gym":
        mine = community.linked_gym_ids(profile)
        posts = posts.filter(author__gym_links__gym_id__in=mine).distinct()
    if topic:
        if topic not in Topic.values:
            raise InvalidDetails("topic", "invalid")
        posts = posts.filter(topic=topic)
    words = " ".join((query or "").split())
    if words:
        match = Q()
        for word in words.split(" ")[:6]:
            match &= Q(text__icontains=word)
        posts = posts.filter(match)
    posts = posts.select_related("author", "challenge").annotate(
        like_count=Count("likes", distinct=True),
        i_liked=Exists(Like.objects.filter(post=OuterRef("pk"), profile=profile)),
        i_saved=Exists(SavedPost.objects.filter(post=OuterRef("pk"), profile=profile)),
    )
    page = max(1, int(page or 1))
    start = (page - 1) * PAGE_SIZE
    window = list(posts[start : start + PAGE_SIZE + 1])
    return FeedPage(
        posts=window[:PAGE_SIZE],
        page=page,
        has_next=len(window) > PAGE_SIZE,
        has_previous=page > 1,
    )


def mark_new(profile: Profile, posts: list) -> None:
    """Flag the posts made since the feed was last opened, then remember that it was opened."""
    seen = profile.last_feed_seen_at
    for post in posts:
        post.is_new = seen is not None and post.created_at > seen and post.author_id != profile.pk


def feed_opened(profile: Profile) -> None:
    profile.last_feed_seen_at = timezone.now()
    profile.save(update_fields=["last_feed_seen_at"])


def saved_posts(profile: Profile):
    posts = visible_posts().filter(saves__profile=profile).select_related("author", "challenge")
    return posts.annotate(
        like_count=Count("likes", distinct=True),
        i_liked=Exists(Like.objects.filter(post=OuterRef("pk"), profile=profile)),
        i_saved=Exists(SavedPost.objects.filter(post=OuterRef("pk"), profile=profile)),
    ).order_by("-saves__created_at")


def posts_by(profile: Profile, viewer: Profile):
    posts = visible_posts().filter(author=profile).select_related("author", "challenge")
    return posts.annotate(
        like_count=Count("likes", distinct=True),
        i_liked=Exists(Like.objects.filter(post=OuterRef("pk"), profile=viewer)),
        i_saved=Exists(SavedPost.objects.filter(post=OuterRef("pk"), profile=viewer)),
    )[:30]


def one_post(profile: Profile, public_id) -> Post:
    """A visible post with its counts, or Post.DoesNotExist."""
    return (
        visible_posts()
        .select_related("author", "challenge")
        .annotate(
            like_count=Count("likes", distinct=True),
            i_liked=Exists(Like.objects.filter(post=OuterRef("pk"), profile=profile)),
            i_saved=Exists(SavedPost.objects.filter(post=OuterRef("pk"), profile=profile)),
        )
        .get(public_id=public_id)
    )


def decorate(posts) -> list:
    """Give each post what its card needs: the link to show, the notices, the badge, the result."""
    posts = list(posts)
    checkable = [p.pk for p in posts if p.kind in (PostKind.RECORD, PostKind.ENTRY)]
    badges = {
        v.post_id: v.coach
        for v in Verification.objects.filter(
            post_id__in=checkable, withdrawn_at__isnull=True
        ).select_related("coach")
    }
    for post in posts:
        post.link = link_of(post)
        post.health_notice = shows_health_notice(post)
        post.filming_notice = shows_filming_notice(post)
        post.verified_by = badges.get(post.pk)
        if post.kind == PostKind.ENTRY and post.challenge is not None:
            post.result_label = (
                f"{post.result:f}".rstrip("0").rstrip(".") + f" {post.challenge.unit}"
            )
        elif post.kind == PostKind.CHALLENGE:
            post.result_label = post.get_unit_display()
    return posts


def embed_kinds(posts) -> set[str]:
    """Which platforms' scripts a page needs for the posts it shows."""
    return {p.link.kind for p in posts if getattr(p, "link", None)}
