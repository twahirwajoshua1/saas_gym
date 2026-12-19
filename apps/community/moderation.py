"""
Reports and what the platform team does about them.

Moderation is our job, never the gym owner's: owners are not shown reports. Only
platform staff read them. Every action by staff is written to the audit log with
no gym (it belongs to the platform, not to a gym).
"""

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone

from apps.audit import services as audit
from apps.community import services as community
from apps.community import social
from apps.community.models import (
    Conversation,
    Crew,
    CrewInvite,
    CrewMessage,
    Follow,
    GymLink,
    Like,
    MeetupJoin,
    Message,
    Notification,
    Post,
    PostView,
    Profile,
    Report,
    ReportOutcome,
    ReportReason,
    SavedPost,
    WitnessRequest,
)
from apps.members.services import InvalidDetails

AUTO_HIDE_AT = 3  # three different people reporting a post hides it until it is reviewed
NOTE_MAX = 300


def require_platform_staff(user) -> None:
    if not (user and user.is_authenticated and user.is_staff and user.is_active):
        raise PermissionDenied("Only platform staff may do this.")


# --- Reporting ---


@transaction.atomic
def report(
    reporter: Profile,
    *,
    reason: str,
    note: str = "",
    post: Post | None = None,
    message: Message | None = None,
    profile: Profile | None = None,
) -> Report:
    """Report one post, one message sent to me, or one person. Once per reporter per target."""
    if sum(x is not None for x in (post, message, profile)) != 1:
        raise InvalidDetails("report", "invalid")
    if reason not in ReportReason.values:
        raise InvalidDetails("reason", "invalid")
    note = " ".join((note or "").split())
    if len(note) > NOTE_MAX:
        raise InvalidDetails("note", "too_long")
    if reporter.removed_at is not None:
        raise PermissionDenied("You cannot report right now.")
    if post is not None and (post.author_id == reporter.pk or post.deleted_at is not None):
        raise InvalidDetails("report", "invalid")
    if message is not None and message.recipient_id != reporter.pk:
        raise PermissionDenied("You can report only messages sent to you.")
    if profile is not None and profile.pk == reporter.pk:
        raise InvalidDetails("report", "invalid")
    target = {"post": post, "message": message, "profile": profile}
    already = Report.objects.filter(
        reporter=reporter, **{k: v for k, v in target.items() if v is not None}
    ).exists()
    if already:
        raise InvalidDetails("report", "already")
    made = Report.objects.create(
        reporter=reporter,
        reason=reason,
        note=note,
        message_text=message.text if message is not None else "",
        **target,
    )
    if post is not None:
        _auto_hide(post)
    return made


def _auto_hide(post: Post) -> None:
    reporters = Report.objects.filter(post=post).values("reporter").distinct().count()
    if reporters >= AUTO_HIDE_AT and post.hidden_at is None:
        post.hidden_at = timezone.now()
        post.hidden_reason = "reports"
        post.save(update_fields=["hidden_at", "hidden_reason"])
        community.notify(
            post.author,
            "moderation",
            "A post of yours is hidden while we review it.",
            "me",
            "",
        )


# --- What the platform team sees ---


def open_count(user) -> int:
    """The number shown beside Reports in the platform menu."""
    if not (user and user.is_authenticated and user.is_staff):
        return 0
    return Report.objects.filter(resolved_at__isnull=True).count()


def reports_list(user, *, show_resolved: bool = False):
    require_platform_staff(user)
    found = Report.objects.select_related("reporter", "post__author", "message__sender", "profile")
    found = (
        found.exclude(resolved_at__isnull=True)
        if show_resolved
        else found.filter(resolved_at__isnull=True)
    )
    return found[:200]


def one_report(user, report_id: int) -> Report:
    require_platform_staff(user)
    return Report.objects.select_related(
        "reporter", "post__author", "message__sender", "profile"
    ).get(pk=report_id)


def _close(report: Report, user, outcome: str) -> None:
    """Resolve this report and every other open report about the same thing."""
    same = Report.objects.filter(resolved_at__isnull=True)
    if report.post_id:
        same = same.filter(post_id=report.post_id)
    elif report.profile_id:
        same = same.filter(profile_id=report.profile_id)
    else:
        same = same.filter(pk=report.pk)
    same.update(resolved_at=timezone.now(), resolved_by=user.person, outcome=outcome)


def _audit(user, action: str, summary: str, target) -> None:
    audit.record(action=action, summary=summary, gym=None, actor=user.person, target=target)


def _subject_profile(report: Report) -> Profile | None:
    if report.post_id:
        return report.post.author
    if report.profile_id:
        return report.profile
    if report.message_id:
        return report.message.sender
    return None


@transaction.atomic
def dismiss(user, report: Report) -> None:
    require_platform_staff(user)
    _close(report, user, ReportOutcome.DISMISSED)
    _audit(user, "community.report_dismissed", f"Dismissed report {report.pk}", report)


@transaction.atomic
def hide_post(user, report: Report) -> None:
    require_platform_staff(user)
    post = report.post
    if post is None:
        raise InvalidDetails("report", "no_post")
    post.hidden_at = timezone.now()
    post.hidden_reason = "staff"
    post.save(update_fields=["hidden_at", "hidden_reason"])
    _close(report, user, ReportOutcome.POST_HIDDEN)
    _audit(user, "community.post_hidden", f"Hid a post by @{post.author.username}", post)
    community.notify(
        post.author, "moderation", "A post of yours was hidden after a report.", "me", ""
    )


@transaction.atomic
def restore_post(user, report: Report) -> None:
    require_platform_staff(user)
    post = report.post
    if post is None:
        raise InvalidDetails("report", "no_post")
    post.hidden_at = None
    post.hidden_reason = ""
    post.save(update_fields=["hidden_at", "hidden_reason"])
    _close(report, user, ReportOutcome.POST_RESTORED)
    _audit(user, "community.post_restored", f"Restored a post by @{post.author.username}", post)
    community.notify(post.author, "moderation", "A post of yours is visible again.", "me", "")


@transaction.atomic
def stop_posting(user, report: Report) -> None:
    require_platform_staff(user)
    person = _subject_profile(report)
    if person is None:
        raise InvalidDetails("report", "no_person")
    person.posting_blocked = True
    person.save(update_fields=["posting_blocked"])
    _close(report, user, ReportOutcome.POSTING_STOPPED)
    _audit(
        user,
        "community.posting_stopped",
        f"Stopped @{person.username} from posting",
        person,
    )


@transaction.atomic
def remove_person(user, report: Report) -> None:
    """Take a person out of the community entirely and wipe what they made."""
    require_platform_staff(user)
    person = _subject_profile(report)
    if person is None:
        raise InvalidDetails("report", "no_person")
    name = person.username
    now = timezone.now()
    person.removed_at = now
    person.posting_blocked = True
    person.about = ""
    person.photo = None
    person.save(update_fields=["removed_at", "posting_blocked", "about", "photo"])
    for post in Post.objects.filter(author=person, deleted_at__isnull=True):
        post.deleted_at = now
        post.text, post.link_url, post.link_kind, post.photo = "", "", "", None
        post.save(update_fields=["deleted_at", "text", "link_url", "link_kind", "photo"])
    Message.objects.filter(sender=person).delete()
    Message.objects.filter(recipient=person).delete()
    Conversation.objects.filter(person_low=person).delete()
    Conversation.objects.filter(person_high=person).delete()
    Like.objects.filter(profile=person).delete()
    SavedPost.objects.filter(profile=person).delete()
    Follow.objects.filter(follower=person).delete()
    Follow.objects.filter(trainer=person).delete()
    for group in list(Crew.objects.filter(members__profile=person)):
        social.leave(person, group)  # the crew passes to the next person, or ends if empty
    CrewInvite.objects.filter(to_profile=person).delete()
    CrewInvite.objects.filter(from_profile=person).delete()
    CrewMessage.objects.filter(sender=person).delete()
    MeetupJoin.objects.filter(profile=person).delete()
    WitnessRequest.objects.filter(member=person).delete()
    WitnessRequest.objects.filter(coach=person).delete()
    Notification.objects.filter(recipient=person).delete()
    PostView.objects.filter(profile=person).update(profile=None)
    GymLink.objects.filter(profile=person).delete()
    _close(report, user, ReportOutcome.PERSON_REMOVED)
    _audit(user, "community.person_removed", f"Removed @{name} from the community", person)
