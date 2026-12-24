"""
Community tables. **None of these belongs to one gym.** They are shared across
the country and hold only what a person chose to share (a username, a photo,
posts). They never copy a phone number, an email address, a payment, a
membership or a card link: `tests/test_community_boundary.py` checks that.

The two bridges to gym data are `GymLink` (which gyms this person trains at)
and, later, `WeekTally` (which days they visited which gym).
"""

import uuid

from django.db import models
from django.utils import timezone

from apps.gyms.models import Gym
from apps.people.models import Person


class ProfileKind(models.TextChoices):
    MEMBER = "member", "Member"
    TRAINER = "trainer", "Coach"
    GYM = "gym", "Gym"


class Profile(models.Model):
    """
    Who somebody is in the community. A person has one member profile and, if
    they are also a trainer, a separate trainer profile: a trainer is always a
    trainer and the two are never merged.
    """

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    # A gym's own profile (kind "gym") belongs to the gym and has no person: it
    # only posts, and who actually posted is in the gym's activity log.
    person = models.ForeignKey(
        Person, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    gym = models.ForeignKey(
        "gyms.Gym", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    kind = models.CharField(max_length=7, choices=ProfileKind.choices)

    # Chosen on the first visit. Empty until then.
    username = models.CharField(max_length=30, unique=True, null=True, blank=True)  # noqa: DJ001
    photo = models.BinaryField(null=True, blank=True)
    about = models.CharField(max_length=150, blank=True)

    # Copied from the gym's record (or asked on the first visit), only to apply
    # the under-18 rule. Never displayed.
    birth_date = models.DateField(null=True, blank=True)
    parent_consent = models.BooleanField(default=False)

    # "Nutritionist", "Doctor"...: set only when platform staff have checked a person's
    # proof. Shown as a badge next to their name on every profile they have.
    verified_as = models.CharField(max_length=20, blank=True)

    posting_blocked = models.BooleanField(default=False)
    # "Hide my activity", like WhatsApp's last seen: hide yours and you cannot see others'.
    hide_activity = models.BooleanField(default=False)
    # Opt-in: suggest people at the same gym who train at the same times (0052).
    buddy_suggestions = models.BooleanField(default=False)
    removed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_feed_seen_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["person", "kind"], name="one_profile_per_kind"),
            models.UniqueConstraint(
                fields=["gym"], condition=models.Q(kind="gym"), name="one_profile_per_gym"
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(kind="gym", person__isnull=True, gym__isnull=False)
                    | (~models.Q(kind="gym") & models.Q(person__isnull=False, gym__isnull=True))
                ),
                name="gym_profile_has_a_gym_others_a_person",
            ),
        ]

    def __str__(self):
        return self.username or f"(no name yet) {self.public_id}"

    @property
    def is_trainer(self) -> bool:
        return self.kind == ProfileKind.TRAINER

    @property
    def is_gym(self) -> bool:
        return self.kind == ProfileKind.GYM

    @property
    def is_official(self) -> bool:
        """A coach or a gym: the profiles somebody can follow."""
        return self.kind in (ProfileKind.TRAINER, ProfileKind.GYM)


class GymLink(models.Model):
    """
    "This profile trains at this gym." Written only when the profile is opened
    from that gym (a member's or employee's card of that gym, or a trainer's
    staff assignment there). Never shown on the profile. It is how the "My gym"
    feed, a gym's own statistics, and which coaches may verify are decided,
    without reading any gym's private data.
    """

    profile = models.ForeignKey(Profile, on_delete=models.CASCADE, related_name="gym_links")
    gym = models.ForeignKey(Gym, on_delete=models.CASCADE, related_name="+")
    since = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["profile", "gym"], name="one_link_per_profile_gym"),
        ]

    def __str__(self):
        return f"{self.profile_id} trains at {self.gym_id}"


class PostKind(models.TextChoices):
    TIP = "tip", "Tip"
    TUTORIAL = "tutorial", "Tutorial"
    RECORD = "record", "Personal record"
    CHALLENGE = "challenge", "Challenge"
    ENTRY = "entry", "Challenge entry"
    MEETUP = "meetup", "Meet-up"


class Topic(models.TextChoices):
    TRAINING = "training", "Training"
    NUTRITION = "nutrition", "Nutrition"
    HEALTH = "health", "Health"
    RECOVERY = "recovery", "Recovery"
    EQUIPMENT = "equipment", "Equipment"
    CLASSES = "classes", "Classes"
    OTHER = "other", "Other"


class LinkKind(models.TextChoices):
    YOUTUBE = "youtube", "YouTube"
    INSTAGRAM = "instagram", "Instagram"
    FACEBOOK = "facebook", "Facebook"
    THREADS = "threads", "Threads"
    TIKTOK = "tiktok", "TikTok"


class Unit(models.TextChoices):
    REPS = "reps", "reps"
    SECONDS = "seconds", "seconds"
    KG = "kg", "kg"
    KM = "km", "km"
    MINUTES = "minutes", "minutes"


class Post(models.Model):
    """
    Something somebody shared. **A post has no gym label**: nobody is asked to
    choose a gym and none is shown. Deleting empties the post but keeps the
    row, so a report about it still makes sense.
    """

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    author = models.ForeignKey(Profile, on_delete=models.PROTECT, related_name="posts")
    kind = models.CharField(max_length=9, choices=PostKind.choices)
    topic = models.CharField(max_length=9, choices=Topic.choices, default=Topic.OTHER)
    text = models.CharField(max_length=2000, blank=True)
    # Only the link is stored; the page shows the platform's own player.
    link_url = models.CharField(max_length=300, blank=True)
    link_kind = models.CharField(max_length=9, choices=LinkKind.choices, blank=True)
    photo = models.BinaryField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    deleted_at = models.DateTimeField(null=True, blank=True)
    hidden_at = models.DateTimeField(null=True, blank=True)
    hidden_reason = models.CharField(max_length=20, blank=True)

    # Challenges: what is measured, which way is better, and when it closes.
    unit = models.CharField(max_length=7, choices=Unit.choices, blank=True)
    higher_is_better = models.BooleanField(default=True)
    ends_on = models.DateField(null=True, blank=True)
    # A meet-up has a start time and a place (a gym's name or free text).
    starts_at = models.DateTimeField(null=True, blank=True)
    place = models.CharField(max_length=80, blank=True)
    # An entry answers one challenge and carries a result.
    challenge = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="entries"
    )
    result = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"{self.kind} by {self.author_id}"

    @property
    def is_visible(self) -> bool:
        return self.deleted_at is None and self.hidden_at is None


class Like(models.Model):
    profile = models.ForeignKey(Profile, on_delete=models.CASCADE, related_name="likes")
    post = models.ForeignKey(Post, on_delete=models.CASCADE, related_name="likes")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["profile", "post"], name="one_like")]

    def __str__(self):
        return f"{self.profile_id} likes {self.post_id}"


class Follow(models.Model):
    """Somebody follows a coach. Only coach profiles can be followed."""

    follower = models.ForeignKey(Profile, on_delete=models.CASCADE, related_name="following")
    trainer = models.ForeignKey(Profile, on_delete=models.CASCADE, related_name="followers")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["follower", "trainer"], name="one_follow"),
        ]

    def __str__(self):
        return f"{self.follower_id} follows {self.trainer_id}"


class SavedPost(models.Model):
    profile = models.ForeignKey(Profile, on_delete=models.CASCADE, related_name="saved")
    post = models.ForeignKey(Post, on_delete=models.CASCADE, related_name="saves")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["profile", "post"], name="one_save")]

    def __str__(self):
        return f"{self.profile_id} saved {self.post_id}"


class Verification(models.Model):
    """
    A coach saw it happen. Shown as a green "Verified by @coach" badge and
    nothing about any gym. Withdrawable by the coach.
    """

    post = models.ForeignKey(Post, on_delete=models.CASCADE, related_name="verifications")
    coach = models.ForeignKey(Profile, on_delete=models.CASCADE, related_name="verified")
    created_at = models.DateTimeField(auto_now_add=True)
    withdrawn_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["post", "coach"], name="one_verification_per_coach"),
        ]

    def __str__(self):
        return f"{self.coach_id} verified {self.post_id}"


class WitnessStatus(models.TextChoices):
    PENDING = "pending", "Waiting"
    DONE = "done", "Done"
    CLOSED = "closed", "Closed"


class WitnessRequest(models.Model):
    """ "Come and witness my challenge": a member asks a coach to watch in person."""

    member = models.ForeignKey(Profile, on_delete=models.CASCADE, related_name="witness_asked")
    coach = models.ForeignKey(Profile, on_delete=models.CASCADE, related_name="witness_requests")
    post = models.ForeignKey(Post, on_delete=models.CASCADE, related_name="witness_requests")
    status = models.CharField(
        max_length=7, choices=WitnessStatus.choices, default=WitnessStatus.PENDING
    )
    created_at = models.DateTimeField(auto_now_add=True)
    answered_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.member_id} asks {self.coach_id}"


class PostView(models.Model):
    """
    That a post was opened, played to the end, or marked done. The profile is
    kept for 12 months so a person is not counted twice, then forgotten by
    `community_forget_old_views`; the counts stay. Statistics show counts only.
    """

    profile = models.ForeignKey(Profile, null=True, on_delete=models.SET_NULL, related_name="+")
    post = models.ForeignKey(Post, on_delete=models.CASCADE, related_name="views")
    opened_at = models.DateTimeField(auto_now_add=True)
    finished = models.BooleanField(default=False)
    done = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["profile", "post"],
                condition=models.Q(profile__isnull=False),
                name="one_view_per_person_per_post",
            ),
        ]

    def __str__(self):
        return f"view of {self.post_id}"


class Notification(models.Model):
    """
    Something for one person to see in the app (and, from stage 6, as a push).
    The link is a page name plus one argument, so it works whichever way the
    person came in (member card, employee card, coach login).
    """

    recipient = models.ForeignKey(Profile, on_delete=models.CASCADE, related_name="notifications")
    kind = models.CharField(max_length=20)
    text = models.CharField(max_length=200)
    link_name = models.CharField(max_length=30, blank=True)
    link_arg = models.CharField(max_length=60, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"{self.kind} for {self.recipient_id}"


class Crew(models.Model):
    """
    A named group of friends, like a WhatsApp group: up to 21 people, a group chat,
    and its own activity page. Whoever made it is its admin and can remove people;
    anybody can leave.
    """

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    name = models.CharField(max_length=40)
    admin = models.ForeignKey(Profile, on_delete=models.CASCADE, related_name="crews_run")
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name


class CrewMember(models.Model):
    """One person in one crew. `muted` silences the crew's chat without leaving."""

    crew = models.ForeignKey(Crew, on_delete=models.CASCADE, related_name="members")
    profile = models.ForeignKey(Profile, on_delete=models.CASCADE, related_name="crew_places")
    joined_at = models.DateTimeField(auto_now_add=True)
    last_read_at = models.DateTimeField(default=timezone.now)
    muted = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["crew", "profile"], name="one_place_per_crew"),
        ]

    def __str__(self):
        return f"{self.profile_id} in {self.crew_id}"


class CrewInvite(models.Model):
    """An invitation that lapses after 7 days. Saying no deletes it; nobody is told."""

    crew = models.ForeignKey(Crew, on_delete=models.CASCADE, related_name="invites")
    to_profile = models.ForeignKey(Profile, on_delete=models.CASCADE, related_name="crew_invites")
    from_profile = models.ForeignKey(Profile, on_delete=models.CASCADE, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["crew", "to_profile"], name="one_invite_per_crew"),
        ]

    def __str__(self):
        return f"{self.to_profile_id} to {self.crew_id}"


class CrewMessage(models.Model):
    """One line in a crew's group chat."""

    crew = models.ForeignKey(Crew, on_delete=models.CASCADE, related_name="chat")
    sender = models.ForeignKey(Profile, on_delete=models.CASCADE, related_name="+")
    text = models.CharField(max_length=1000)
    sent_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["sent_at", "id"]

    def __str__(self):
        return f"{self.sender_id} in {self.crew_id}"


class MeetupJoin(models.Model):
    """ "I'm in" for a meet-up, with an optional note of up to 100 characters."""

    profile = models.ForeignKey(Profile, on_delete=models.CASCADE, related_name="meetup_joins")
    post = models.ForeignKey(Post, on_delete=models.CASCADE, related_name="joins")
    note = models.CharField(max_length=100, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["profile", "post"], name="one_join")]

    def __str__(self):
        return f"{self.profile_id} in {self.post_id}"


class ConversationStatus(models.TextChoices):
    REQUEST = "request", "Request"
    ACCEPTED = "accepted", "Accepted"
    IGNORED = "ignored", "Ignored"


class Conversation(models.Model):
    """
    The state of messaging between two people who are not in each other's crew.
    `requester` sent the first message. `person_low` is the lower profile id, so a
    pair has exactly one row.
    """

    person_low = models.ForeignKey(Profile, on_delete=models.CASCADE, related_name="+")
    person_high = models.ForeignKey(Profile, on_delete=models.CASCADE, related_name="+")
    requester = models.ForeignKey(Profile, on_delete=models.CASCADE, related_name="+")
    status = models.CharField(
        max_length=10, choices=ConversationStatus.choices, default=ConversationStatus.REQUEST
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["person_low", "person_high"], name="one_conversation")
        ]

    def __str__(self):
        return f"{self.person_low_id}/{self.person_high_id}"


class Message(models.Model):
    sender = models.ForeignKey(Profile, on_delete=models.CASCADE, related_name="messages_sent")
    recipient = models.ForeignKey(
        Profile, on_delete=models.CASCADE, related_name="messages_received"
    )
    text = models.CharField(max_length=1000)
    sent_at = models.DateTimeField(auto_now_add=True)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["sent_at", "id"]
        indexes = [models.Index(fields=["recipient", "read_at"])]

    def __str__(self):
        return f"message {self.pk}"


class ReportReason(models.TextChoices):
    OFFENSIVE = "offensive", "Offensive or abusive"
    NUDITY = "nudity", "Nudity or sexual content"
    VIOLENCE = "violence", "Violence"
    SPAM = "spam", "Spam"
    NO_CONSENT = "in_this_video_without_consent", "I am in this video and did not agree"
    OTHER = "other", "Something else"


class ReportOutcome(models.TextChoices):
    DISMISSED = "dismissed", "Dismissed"
    POST_HIDDEN = "post_hidden", "Post hidden"
    POST_RESTORED = "post_restored", "Post restored"
    POSTING_STOPPED = "posting_stopped", "Person stopped from posting"
    PERSON_REMOVED = "person_removed", "Person removed from the community"


class Report(models.Model):
    """
    Somebody reports a post, a message sent to them, or a person. Only platform staff
    read reports; the gym owner is never involved.
    """

    reporter = models.ForeignKey(Profile, on_delete=models.CASCADE, related_name="reports_made")
    post = models.ForeignKey(
        Post, null=True, blank=True, on_delete=models.CASCADE, related_name="reports"
    )
    message = models.ForeignKey(
        Message, null=True, blank=True, on_delete=models.SET_NULL, related_name="reports"
    )
    profile = models.ForeignKey(
        Profile, null=True, blank=True, on_delete=models.CASCADE, related_name="reports_about"
    )
    # The words of a reported message, kept so the report can still be read if the
    # message is later wiped.
    message_text = models.CharField(max_length=1000, blank=True)
    reason = models.CharField(max_length=30, choices=ReportReason.choices)
    note = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    resolved_by = models.ForeignKey(
        Person, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    outcome = models.CharField(max_length=20, choices=ReportOutcome.choices, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["reporter", "post"],
                condition=models.Q(post__isnull=False),
                name="one_post_report",
            ),
            models.UniqueConstraint(
                fields=["reporter", "message"],
                condition=models.Q(message__isnull=False),
                name="one_message_report",
            ),
            models.UniqueConstraint(
                fields=["reporter", "profile"],
                condition=models.Q(profile__isnull=False),
                name="one_profile_report",
            ),
        ]

    def __str__(self):
        return f"report {self.pk}"


class PushSubscription(models.Model):
    """
    One phone (browser) that agreed to receive notifications for one profile. The
    endpoint and keys come from the browser. `open_url` is the page that opens when
    the notification is tapped (the same door the person used to subscribe).
    """

    profile = models.ForeignKey(
        Profile, on_delete=models.CASCADE, related_name="push_subscriptions"
    )
    endpoint = models.TextField(unique=True)
    p256dh = models.CharField(max_length=200)
    auth = models.CharField(max_length=100)
    open_url = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"push for {self.profile_id}"


class WeekTally(models.Model):
    """
    "This profile visited this gym on this day." Written when a check-in is recorded,
    and nothing else from the check-in is copied. It feeds streaks, the attendance
    boards and crew totals without any gym's private data leaving that gym.
    """

    profile = models.ForeignKey(Profile, on_delete=models.CASCADE, related_name="tallies")
    day = models.DateField()
    gym = models.ForeignKey(Gym, on_delete=models.CASCADE, related_name="+")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["profile", "day", "gym"], name="one_tally_per_day")
        ]
        indexes = [models.Index(fields=["gym", "day"])]

    def __str__(self):
        return f"{self.profile_id} at {self.gym_id} on {self.day}"


class Profession(models.TextChoices):
    NUTRITIONIST = "nutritionist", "Nutritionist"
    DOCTOR = "doctor", "Doctor"
    PHYSIOTHERAPIST = "physio", "Physiotherapist"
    PERSONAL_TRAINER = "trainer", "Personal trainer"


class ExpertStatus(models.TextChoices):
    PENDING = "pending", "Waiting for a check"
    APPROVED = "approved", "Verified"
    REFUSED = "refused", "Not verified"
    REVOKED = "revoked", "Taken away"


class ExpertCredential(models.Model):
    """
    A person's request to wear a verified badge (like a tick on Instagram): the
    profession they claim and a picture of their proof. Platform staff check it. The
    picture is deleted as soon as the decision is made; only who decided, and when,
    is kept. One request per person, shown on every profile they have.
    """

    person = models.OneToOneField(Person, on_delete=models.PROTECT, related_name="credential")
    profession = models.CharField(max_length=20, choices=Profession.choices)
    note = models.CharField(max_length=150, blank=True)
    proof = models.BinaryField(null=True, blank=True)
    status = models.CharField(
        max_length=10, choices=ExpertStatus.choices, default=ExpertStatus.PENDING
    )
    reason = models.CharField(max_length=150, blank=True)  # why it was refused or taken away
    applied_at = models.DateTimeField(auto_now_add=True)
    decided_at = models.DateTimeField(null=True, blank=True)
    decided_by = models.ForeignKey(Person, null=True, on_delete=models.SET_NULL, related_name="+")

    def __str__(self):
        return f"{self.person_id}: {self.profession} ({self.status})"


class FoodItem(models.Model):
    """
    One Rwandan food with its energy, written and signed by a verified
    nutritionist (decision 0052). Nobody else adds figures, so none are invented.
    Withdrawn, never deleted, so what was shown stays explainable.
    """

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    name = models.CharField(max_length=80)
    portion = models.CharField(max_length=60)  # "1 cup cooked (200 g)"
    kcal = models.PositiveIntegerField()
    note = models.CharField(max_length=200, blank=True)
    signed_by = models.ForeignKey(Person, on_delete=models.PROTECT, related_name="+")
    signed_at = models.DateTimeField(auto_now_add=True)
    withdrawn_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["name", "id"]

    def __str__(self):
        return f"{self.name}: {self.kcal} kcal per {self.portion}"


class NutritionQuestion(models.Model):
    """
    "Ask a nutritionist": a public question from someone in the community, and
    the answer of a verified nutritionist. Shown by week once answered.
    """

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    asked_by = models.ForeignKey(Profile, on_delete=models.CASCADE, related_name="+")
    question = models.CharField(max_length=300)
    asked_at = models.DateTimeField(auto_now_add=True)
    answer = models.TextField(blank=True, max_length=1500)
    answered_by = models.ForeignKey(
        Person, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    answered_at = models.DateTimeField(null=True, blank=True)
    hidden_at = models.DateTimeField(null=True, blank=True)  # removed by a nutritionist or staff

    class Meta:
        ordering = ["-asked_at"]

    def __str__(self):
        return self.question[:60]


class ExpertAccess(models.Model):
    """
    The personal link of an expert the platform team signed up directly: one of
    the few with exceptional talent who belong to no gym (decided 2026-12-24).
    Every other nutritionist joins a gym as a member, then asks for the badge.
    The link is their way in, like a member's card link; it can be taken away.
    """

    person = models.OneToOneField(Person, on_delete=models.PROTECT, related_name="expert_access")
    token = models.CharField(max_length=64, unique=True)
    created_by = models.ForeignKey(Person, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"Expert link for {self.person_id}"
