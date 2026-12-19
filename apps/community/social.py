"""
Crews, meet-ups and private messages.

A crew is mutual and holds at most 21 people. A meet-up is a post people can join,
across gyms. Messages are free between crew members; a stranger may send one
message, which waits as a request until the other person accepts it.
"""

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.community import posts
from apps.community import services as community
from apps.community.blocked_words import contains_blocked_word
from apps.community.models import (
    Conversation,
    ConversationStatus,
    CrewLink,
    CrewStatus,
    Follow,
    MeetupJoin,
    Message,
    Post,
    PostKind,
    Profile,
)
from apps.members.services import InvalidDetails

CREW_MAX = 21
MESSAGE_MAX = 1000
NOTE_MAX = 100


def _live(profile: Profile) -> bool:
    return profile.removed_at is None and bool(profile.username)


# --- Crew ---


def crew_count(profile: Profile) -> int:
    return CrewLink.objects.filter(
        Q(from_profile=profile) | Q(to_profile=profile), status=CrewStatus.ACCEPTED
    ).count()


def _link_between(one: Profile, other: Profile) -> CrewLink | None:
    return CrewLink.objects.filter(
        Q(from_profile=one, to_profile=other) | Q(from_profile=other, to_profile=one)
    ).first()


def crew_state(me: Profile, other: Profile) -> str:
    """`none`, `sent` (I asked), `received` (they asked me) or `crew`."""
    link = _link_between(me, other)
    if link is None:
        return "none"
    if link.status == CrewStatus.ACCEPTED:
        return "crew"
    return "sent" if link.from_profile_id == me.pk else "received"


@transaction.atomic
def request_crew(me: Profile, other: Profile) -> CrewLink:
    community.require_taking_part(me)
    if other.pk == me.pk or not _live(other):
        raise InvalidDetails("crew", "invalid")
    existing = _link_between(me, other)
    if existing is not None:
        if existing.status == CrewStatus.PENDING and existing.to_profile_id == me.pk:
            return accept_crew(me, other)  # they had already asked: asking back means yes
        return existing
    if crew_count(me) >= CREW_MAX:
        raise InvalidDetails("crew", "you_are_full")
    if crew_count(other) >= CREW_MAX:
        raise InvalidDetails("crew", "they_are_full")
    link = CrewLink.objects.create(from_profile=me, to_profile=other)
    community.notify(
        other, "crew_request", f"@{me.username} would like to join your crew.", "crew", ""
    )
    return link


@transaction.atomic
def accept_crew(me: Profile, other: Profile) -> CrewLink:
    link = CrewLink.objects.filter(
        from_profile=other, to_profile=me, status=CrewStatus.PENDING
    ).first()
    if link is None:
        raise InvalidDetails("crew", "no_request")
    community.require_taking_part(me)
    if crew_count(me) >= CREW_MAX:
        raise InvalidDetails("crew", "you_are_full")
    if crew_count(other) >= CREW_MAX:
        raise InvalidDetails("crew", "they_are_full")
    link.status = CrewStatus.ACCEPTED
    link.accepted_at = timezone.now()
    link.save(update_fields=["status", "accepted_at"])
    community.notify(
        other, "crew_accepted", f"@{me.username} joined your crew.", "person", me.username
    )
    return link


def decline_crew(me: Profile, other: Profile) -> None:
    """Say no to a request (silently), cancel my own request, or leave a crew."""
    link = _link_between(me, other)
    if link is not None:
        link.delete()


def crew_of(profile: Profile) -> list[Profile]:
    return list(Profile.objects.filter(pk__in=community.crew_ids(profile)).order_by("username"))


def crew_requests_for(profile: Profile) -> list[Profile]:
    links = CrewLink.objects.filter(to_profile=profile, status=CrewStatus.PENDING).select_related(
        "from_profile"
    )
    return [link.from_profile for link in links if _live(link.from_profile)]


# --- Meet-ups ---


@transaction.atomic
def create_meetup(profile: Profile, *, topic: str, text: str, starts_at, place: str) -> Post:
    community.require_taking_part(profile)
    place = " ".join((place or "").split())
    if not place or len(place) > 80 or contains_blocked_word(place):
        raise InvalidDetails("place", "invalid")
    if starts_at is None or starts_at <= timezone.now():
        raise InvalidDetails("starts_at", "invalid")
    made = posts._make_post(
        profile,
        kind=PostKind.MEETUP,
        topic=topic,
        text=text or "Training together",
        starts_at=starts_at,
        place=place,
    )
    audience = community.crew_ids(profile) | set(
        Follow.objects.filter(trainer=profile).values_list("follower_id", flat=True)
    )
    for person in Profile.objects.filter(pk__in=audience, removed_at__isnull=True):
        community.notify(
            person, "meetup", f"@{profile.username} planned a meet-up.", "post", str(made.public_id)
        )
    return made


def _meetup(post: Post) -> Post:
    if post.kind != PostKind.MEETUP or not post.is_visible:
        raise InvalidDetails("post", "gone")
    return post


@transaction.atomic
def join_meetup(profile: Profile, post: Post, note: str = "") -> MeetupJoin:
    community.require_taking_part(profile)
    _meetup(post)
    if post.starts_at <= timezone.now():
        raise InvalidDetails("post", "meetup_over")
    note = " ".join((note or "").split())
    if len(note) > NOTE_MAX:
        raise InvalidDetails("note", "too_long")
    if contains_blocked_word(note):
        raise InvalidDetails("note", "blocked")
    joined, _ = MeetupJoin.objects.update_or_create(
        profile=profile, post=post, defaults={"note": note}
    )
    return joined


def leave_meetup(profile: Profile, post: Post) -> None:
    MeetupJoin.objects.filter(profile=profile, post=post).delete()


def joins_for(post: Post):
    return MeetupJoin.objects.filter(post=post).select_related("profile").order_by("created_at")


def has_joined(profile: Profile, post: Post) -> bool:
    return MeetupJoin.objects.filter(profile=profile, post=post).exists()


# --- Messages ---


def _pair(one: Profile, other: Profile):
    return (one, other) if one.pk < other.pk else (other, one)


def conversation_between(one: Profile, other: Profile) -> Conversation | None:
    low, high = _pair(one, other)
    return Conversation.objects.filter(person_low=low, person_high=high).first()


def can_send(me: Profile, other: Profile) -> str:
    """`yes`, `request` (my first message will be a request) or `wait` (waiting for them)."""
    if other.pk in community.crew_ids(me):
        return "yes"
    found = conversation_between(me, other)
    if found is None:
        return "request"
    if found.status == ConversationStatus.ACCEPTED or found.requester_id != me.pk:
        return "yes"
    return "wait"


@transaction.atomic
def send_message(me: Profile, other: Profile, text: str) -> Message:
    community.require_taking_part(me)
    if other.pk == me.pk or not _live(other):
        raise InvalidDetails("message", "invalid")
    text = (text or "").strip()
    if not text:
        raise InvalidDetails("message", "empty")
    if len(text) > MESSAGE_MAX:
        raise InvalidDetails("message", "too_long")
    if contains_blocked_word(text):
        raise InvalidDetails("message", "blocked")
    way = can_send(me, other)
    if way == "wait":
        raise InvalidDetails("message", "waiting")
    if way == "request":
        low, high = _pair(me, other)
        Conversation.objects.create(person_low=low, person_high=high, requester=me)
    else:
        found = conversation_between(me, other)
        if found is not None and found.status != ConversationStatus.ACCEPTED:
            # The person who was asked is replying: that accepts the request.
            found.status = ConversationStatus.ACCEPTED
            found.save(update_fields=["status"])
    sent = Message.objects.create(sender=me, recipient=other, text=text)
    community.notify(
        other,
        "request" if way == "request" else "message",
        f"@{me.username} sent you a message request."
        if way == "request"
        else f"New message from @{me.username}.",
        "thread",
        me.username,
    )
    return sent


def answer_request(me: Profile, other: Profile, *, accept: bool) -> None:
    """Accept or silently ignore a message request. The sender is never told."""
    found = conversation_between(me, other)
    if found is None or found.requester_id != other.pk:
        raise InvalidDetails("message", "no_request")
    found.status = ConversationStatus.ACCEPTED if accept else ConversationStatus.IGNORED
    found.save(update_fields=["status"])


def thread(me: Profile, other: Profile) -> list[Message]:
    """The messages between two people, oldest first. Opening them marks mine as read."""
    messages = list(
        Message.objects.filter(
            Q(sender=me, recipient=other) | Q(sender=other, recipient=me)
        ).order_by("sent_at", "id")[:200]
    )
    Message.objects.filter(sender=other, recipient=me, read_at__isnull=True).update(
        read_at=timezone.now()
    )
    return messages


def request_from(me: Profile, other: Profile) -> bool:
    """Is there a message request from `other` waiting for my answer?"""
    found = conversation_between(me, other)
    return (
        found is not None
        and found.requester_id == other.pk
        and found.status == ConversationStatus.REQUEST
    )


def inbox(me: Profile) -> dict:
    """
    My conversations: `people` (accepted or crew, newest first, each with unread count)
    and `requests` (strangers waiting for an answer). Ignored requests are hidden.
    """
    sent = Message.objects.filter(sender=me).values_list("recipient_id", flat=True)
    got = Message.objects.filter(recipient=me).values_list("sender_id", flat=True)
    others = {p.pk: p for p in Profile.objects.filter(pk__in=set(sent) | set(got))}
    rows, requests = [], []
    for other in others.values():
        last = (
            Message.objects.filter(Q(sender=me, recipient=other) | Q(sender=other, recipient=me))
            .order_by("-sent_at", "-id")
            .first()
        )
        unread = Message.objects.filter(sender=other, recipient=me, read_at__isnull=True).count()
        row = {"person": other, "last": last, "unread": unread}
        found = conversation_between(me, other)
        if found is not None and found.status != ConversationStatus.ACCEPTED:
            if (
                found.requester_id == other.pk
                and found.status == ConversationStatus.REQUEST
                and other.pk not in community.crew_ids(me)
            ):
                requests.append(row)
            continue
        rows.append(row)
    rows.sort(key=lambda r: r["last"].sent_at, reverse=True)
    requests.sort(key=lambda r: r["last"].sent_at, reverse=True)
    return {"people": rows, "requests": requests}


def unread_messages(me: Profile) -> int:
    return Message.objects.filter(recipient=me, read_at__isnull=True).count()
