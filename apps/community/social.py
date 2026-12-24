"""
Crews, meet-ups and private messages.

A crew is a named group of up to 21 people with its own chat; nobody is in more than
5. Whoever made it is its admin. People are invited, except friends already in a crew
with you, who are added straight in. A meet-up is a post people can join, across gyms.
Messages are free between people who share a crew; a stranger may send one message,
which waits as a request until the other person accepts it.
"""

from datetime import timedelta

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.community import posts
from apps.community import services as community
from apps.community.blocked_words import contains_blocked_word
from apps.community.models import (
    Conversation,
    ConversationStatus,
    Crew,
    CrewInvite,
    CrewMember,
    CrewMessage,
    Follow,
    MeetupJoin,
    Message,
    Notification,
    Post,
    PostKind,
    Profile,
    ProfileKind,
)
from apps.members.services import InvalidDetails

CREW_MAX = 21
CREWS_MAX = 5
INVITE_DAYS = 7
NAME_MAX = 40
MESSAGE_MAX = 1000
NOTE_MAX = 100


def _live(profile: Profile) -> bool:
    return profile.removed_at is None and bool(profile.username)


# --- Crews ---


def _fresh(invites):
    """Invitations still alive: they lapse after 7 days."""
    return invites.filter(created_at__gte=timezone.now() - timedelta(days=INVITE_DAYS))


def crews_of(profile: Profile) -> list[Crew]:
    """The crews somebody is in, newest first."""
    return list(
        Crew.objects.filter(members__profile=profile)
        .select_related("admin")
        .order_by("-created_at", "-id")
    )


def crew_places(crew: Crew) -> int:
    return crew.members.count()


def people_in(crew: Crew) -> list[Profile]:
    """The members still in the community, in the order they joined."""
    places = crew.members.select_related("profile").order_by("joined_at", "id")
    return [p.profile for p in places if p.profile.removed_at is None]


def is_in(crew: Crew, profile: Profile) -> bool:
    return CrewMember.objects.filter(crew=crew, profile=profile).exists()


def share_a_crew(one: Profile, other: Profile) -> bool:
    return other.pk in community.crew_ids(one)


def _require_member(me: Profile, crew: Crew) -> CrewMember:
    place = CrewMember.objects.filter(crew=crew, profile=me).first()
    if place is None:
        raise PermissionDenied("You are not in this crew.")
    return place


def _clean_crew_name(name: str) -> str:
    name = " ".join((name or "").split())
    if not name:
        raise InvalidDetails("name", "required")
    if len(name) > NAME_MAX:
        raise InvalidDetails("name", "too_long")
    if contains_blocked_word(name):
        raise InvalidDetails("name", "blocked")
    return name


@transaction.atomic
def create_crew(me: Profile, name: str) -> Crew:
    """Anybody who may take part can start a crew, up to 5 crews each. They become its admin."""
    community.require_taking_part(me)
    name = _clean_crew_name(name)
    if CrewMember.objects.filter(profile=me).count() >= CREWS_MAX:
        raise InvalidDetails("crew", "you_are_in_too_many")
    crew = Crew.objects.create(name=name, admin=me)
    CrewMember.objects.create(crew=crew, profile=me)
    return crew


def _add(crew: Crew, other: Profile) -> None:
    CrewMember.objects.create(crew=crew, profile=other)
    CrewInvite.objects.filter(crew=crew, to_profile=other).delete()


@transaction.atomic
def invite(me: Profile, crew: Crew, other: Profile) -> str:
    """
    Ask somebody into a crew. Somebody I already share a crew with is added straight
    away; anybody else gets an invitation they can accept or ignore. Returns "added"
    or "invited".
    """
    community.require_taking_part(me)
    _require_member(me, crew)
    if other.pk == me.pk or not _live(other) or other.is_gym:
        raise InvalidDetails("crew", "invalid")
    if is_in(crew, other):
        raise InvalidDetails("crew", "already_in")
    if crew_places(crew) >= CREW_MAX:
        raise InvalidDetails("crew", "crew_is_full")
    if share_a_crew(me, other):
        if CrewMember.objects.filter(profile=other).count() >= CREWS_MAX:
            raise InvalidDetails("crew", "they_are_in_too_many")
        _add(crew, other)
        community.notify(
            other,
            "crew_added",
            f"@{me.username} added you to the crew {crew.name}.",
            "crew_detail",
            str(crew.public_id),
        )
        return "added"
    found = _fresh(CrewInvite.objects.filter(crew=crew, to_profile=other)).first()
    if found is None:
        CrewInvite.objects.filter(crew=crew, to_profile=other).delete()  # a lapsed one
        CrewInvite.objects.create(crew=crew, to_profile=other, from_profile=me)
        community.notify(
            other,
            "crew_request",
            f"@{me.username} invited you to the crew {crew.name}.",
            "crew",
            "",
        )
    return "invited"


def invites_for(profile: Profile) -> list[CrewInvite]:
    """Invitations waiting for me (not lapsed), newest first."""
    found = _fresh(CrewInvite.objects.filter(to_profile=profile)).select_related(
        "crew", "from_profile"
    )
    return [i for i in found.order_by("-created_at") if _live(i.from_profile)]


@transaction.atomic
def accept_invite(me: Profile, crew: Crew) -> CrewMember:
    community.require_taking_part(me)
    found = _fresh(CrewInvite.objects.filter(crew=crew, to_profile=me)).first()
    if found is None:
        raise InvalidDetails("crew", "no_invite")
    if CrewMember.objects.filter(profile=me).count() >= CREWS_MAX:
        raise InvalidDetails("crew", "you_are_in_too_many")
    if crew_places(crew) >= CREW_MAX:
        raise InvalidDetails("crew", "crew_is_full")
    _add(crew, me)
    return CrewMember.objects.get(crew=crew, profile=me)


def decline_invite(me: Profile, crew: Crew) -> None:
    """Say no. Nothing tells the sender."""
    CrewInvite.objects.filter(crew=crew, to_profile=me).delete()


def forget_old_invites() -> int:
    """Remove invitations older than 7 days (the nightly job calls this)."""
    cutoff = timezone.now() - timedelta(days=INVITE_DAYS)
    return CrewInvite.objects.filter(created_at__lt=cutoff).delete()[0]


def _pass_the_crew_on(crew: Crew, leaving: Profile) -> None:
    """When the admin goes, the person who has been in longest takes over; an empty crew ends."""
    next_in_line = (
        CrewMember.objects.filter(crew=crew, profile__removed_at__isnull=True)
        .exclude(profile=leaving)
        .order_by("joined_at", "id")
        .first()
    )
    if next_in_line is None:
        crew.delete()
        return
    crew.admin = next_in_line.profile
    crew.save(update_fields=["admin"])


@transaction.atomic
def leave(me: Profile, crew: Crew) -> None:
    """Anybody may leave at any time, quietly: the chat gets no message."""
    place = _require_member(me, crew)
    place.delete()
    if crew.admin_id == me.pk:
        _pass_the_crew_on(crew, me)
    elif not crew.members.exists():
        crew.delete()


@transaction.atomic
def remove(me: Profile, crew: Crew, other: Profile) -> None:
    """The crew's admin takes somebody out."""
    _require_member(me, crew)
    if crew.admin_id != me.pk:
        raise PermissionDenied("Only the crew's admin can remove people.")
    if other.pk == me.pk:
        raise InvalidDetails("crew", "invalid")
    CrewMember.objects.filter(crew=crew, profile=other).delete()


def set_muted(me: Profile, crew: Crew, on: bool) -> None:
    place = _require_member(me, crew)
    place.muted = bool(on)
    place.save(update_fields=["muted"])


@transaction.atomic
def say(me: Profile, crew: Crew, text: str) -> CrewMessage:
    """A line in the crew's group chat. Everybody not muted is told with a short push."""
    community.require_taking_part(me)
    _require_member(me, crew)
    text = (text or "").strip()
    if not text:
        raise InvalidDetails("message", "empty")
    if len(text) > MESSAGE_MAX:
        raise InvalidDetails("message", "too_long")
    if contains_blocked_word(text):
        raise InvalidDetails("message", "blocked")
    line = CrewMessage.objects.create(crew=crew, sender=me, text=text)
    for place in CrewMember.objects.filter(crew=crew, muted=False).exclude(profile=me):
        # One waiting notice per crew is enough: a busy chat must not flood the list.
        waiting = Notification.objects.filter(
            recipient=place.profile,
            kind="crew_message",
            link_arg=str(crew.public_id),
            read_at__isnull=True,
        )
        if not waiting.exists():
            community.notify(
                place.profile,
                "crew_message",
                f"New messages in the crew {crew.name}.",
                "crew_detail",
                str(crew.public_id),
            )
    return line


def chat(me: Profile, crew: Crew) -> list[CrewMessage]:
    """The latest 200 lines, oldest first. Opening the chat marks it read for me."""
    place = _require_member(me, crew)
    newest = crew.chat.select_related("sender").order_by("-sent_at", "-id")[:200]
    lines = list(newest)[::-1]
    place.last_read_at = timezone.now()
    place.save(update_fields=["last_read_at"])
    return lines


def my_place(me: Profile, crew: Crew) -> CrewMember:
    return _require_member(me, crew)


def crew_rows(me: Profile) -> list[dict]:
    """My crews with how many people and how many unread lines each has."""
    rows = []
    for place in CrewMember.objects.filter(profile=me).select_related("crew"):
        unread = (
            CrewMessage.objects.filter(crew=place.crew, sent_at__gt=place.last_read_at)
            .exclude(sender=me)
            .count()
        )
        rows.append(
            {
                "crew": place.crew,
                "people": crew_places(place.crew),
                "unread": unread,
                "muted": place.muted,
            }
        )
    rows.sort(key=lambda r: r["crew"].created_at, reverse=True)
    return rows


def crews_i_can_invite_to(me: Profile, other: Profile) -> list[Crew]:
    """My crews that `other` is not in yet and that have room."""
    return [c for c in crews_of(me) if not is_in(c, other) and crew_places(c) < CREW_MAX]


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
    if share_a_crew(me, other):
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
    if other.pk == me.pk or not _live(other) or other.is_gym:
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


def glance_for_member(member) -> dict:
    """
    What the member's Home shows about the community: their first crew with its
    unread lines, unread private messages, and the next meet-up they said they
    would join. Reads only; a profile is never created by looking at Home.
    """
    profile = (
        Profile.objects.filter(
            person=member.person, kind=ProfileKind.MEMBER, removed_at__isnull=True
        )
        .filter(username__isnull=False)
        .exclude(username="")
        .first()
    )
    if profile is None:
        return {"profile": None}
    next_meetup = (
        MeetupJoin.objects.filter(profile=profile, post__starts_at__gte=timezone.now())
        .select_related("post")
        .order_by("post__starts_at")
        .first()
    )
    rows = crew_rows(profile)
    return {
        "profile": profile,
        "crew": rows[0] if rows else None,
        "messages": unread_messages(profile),
        "meetup": next_meetup.post if next_meetup else None,
    }
