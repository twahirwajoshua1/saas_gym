import uuid

from django.db import models
from django.utils import timezone

from apps.gyms.models import Branch, GymOwnedModel
from apps.people.models import Person


class DurationUnit(models.TextChoices):
    DAY = "day", "day"
    WEEK = "week", "week"
    MONTH = "month", "month"
    YEAR = "year", "year"


class PackageKind(models.TextChoices):
    TIME = "time", "For a length of time"
    COUNT = "count", "A number of visits"


class JoinedBecause(models.TextChoices):
    """
    How a member came to the gym.

    Asked once, at the desk, when the member is written down. Without it the
    gym can count how many joined but never say what brought them, so it
    cannot tell which of the things it does are working.
    """

    WALK_IN = "walk_in", "Walked in"
    INVITED = "invited", "Invited by a member"
    TRIAL = "trial", "Came on a trial pass"
    COACH = "coach", "Came for a coach"
    COMPANY = "company", "Through their company"
    ONLINE = "online", "Found us online"
    OTHER = "other", "Something else"


class Package(GymOwnedModel):
    """
    Something the gym sells. A package is three things: which services it
    includes, a rule, and a price.

    The rule is one of two kinds.

      time   Use the included services as often as you like for a length of
             time, for example "Gym + swimming, monthly". This is a membership.
      count  A number of visits, for example "15 swimming tickets". The visits
             may run out after a length of time, or never. This is a ticketbook.

    Packages are never deleted. One that is no longer sold is archived
    (is_active = False) so that past sales keep their history.
    """

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    name = models.CharField(max_length=80)

    # Whole Rwandan francs. Money is never stored as a decimal fraction.
    price_rwf = models.PositiveIntegerField()

    kind = models.CharField(max_length=5, choices=PackageKind.choices, default=PackageKind.TIME)

    # What the buyer may use. A package with no services included sells nothing,
    # so every package has at least one.
    included_services = models.ManyToManyField(
        "members.Service", through="members.PackageService", related_name="packages"
    )

    # time: how long the membership lasts, for example 3 + month.
    # count: how long until unused visits run out. Both empty means never.
    duration_count = models.PositiveSmallIntegerField(null=True, blank=True)
    duration_unit = models.CharField(max_length=5, choices=DurationUnit.choices, blank=True)

    # count only: how many visits are bought.
    visit_count = models.PositiveSmallIntegerField(null=True, blank=True)

    is_active = models.BooleanField(default=True)
    # A way in, not a membership: a short free or cheap pass the gym gives
    # someone who has never been. Marked so the gym can count how many of
    # them went on to buy something, which is the only number that says
    # whether the offer is working.
    is_trial = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["price_rwf", "name"]
        constraints = [
            models.UniqueConstraint(fields=["gym", "name"], name="unique_package_name_per_gym"),
            models.CheckConstraint(
                condition=(
                    models.Q(
                        kind="time",
                        duration_count__isnull=False,
                        duration_unit__gt="",
                        visit_count__isnull=True,
                    )
                    | models.Q(kind="count", visit_count__isnull=False)
                ),
                name="package_rule_matches_kind",
            ),
        ]

    def __str__(self):
        return self.name

    @property
    def is_count(self) -> bool:
        return self.kind == PackageKind.COUNT

    @property
    def expires(self) -> bool:
        """Whether a ticketbook from this package runs out. Time packages always do."""
        return self.duration_count is not None and bool(self.duration_unit)

    @property
    def duration_label(self) -> str:
        if not self.expires:
            return "never expires"
        plural = "" if self.duration_count == 1 else "s"
        return f"{self.duration_count} {self.duration_unit}{plural}"

    @property
    def rule_label(self) -> str:
        """The rule in words, for example "15 visits, expires in 3 months"."""
        if not self.is_count:
            return f"{self.duration_label}, as often as you like"
        if not self.expires:
            return f"{self.visit_count} visits, never expires"
        return f"{self.visit_count} visits, expires in {self.duration_label}"


class PackageService(GymOwnedModel):
    """One service a package includes. The owner picks these in Settings."""

    package = models.ForeignKey(Package, on_delete=models.PROTECT, related_name="service_links")
    service = models.ForeignKey("members.Service", on_delete=models.PROTECT, related_name="+")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["package", "service"], name="one_service_row_per_package"
            ),
        ]


class Service(GymOwnedModel):
    """
    A single session the gym sells, for example "Sauna, 5,000 RWF".

    Members pay per use (no membership needed). Company contracts give each
    service their own price. Like packages, services are archived, never deleted.
    """

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    name = models.CharField(max_length=80)
    price_rwf = models.PositiveIntegerField()
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(fields=["gym", "name"], name="unique_service_name_per_gym"),
        ]

    def __str__(self):
        return self.name


class Gender(models.TextChoices):
    FEMALE = "female", "Female"
    MALE = "male", "Male"


class Member(GymOwnedModel):
    """
    A person as a member of one gym.

    The shared Person record is the platform identity (the phone number).
    Everything here belongs to the gym: the name as this gym wrote it, the home
    branch, emergency contact and notes. Another gym that has the same person as
    a member cannot see or change any of it.
    """

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    person = models.ForeignKey(Person, on_delete=models.PROTECT, related_name="member_records")

    full_name = models.CharField(max_length=150)
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, related_name="+")

    gender = models.CharField(max_length=6, choices=Gender.choices, blank=True)
    date_of_birth = models.DateField(null=True, blank=True)
    # Ticked at sign-up for somebody under 18: a parent or guardian agrees that
    # they may post in the community. Without it they may only look.
    parent_consent = models.BooleanField(default=False)
    emergency_contact_name = models.CharField(max_length=150, blank=True)
    emergency_contact_phone = models.CharField(max_length=16, blank=True)
    notes = models.TextField(blank=True)
    # The member's own choice, made in their app: birthday greetings and offers
    # on WhatsApp or SMS. Off until they switch it on (consent must be specific,
    # so it is never part of the terms they agree to when joining).
    wants_offers = models.BooleanField(default=False)

    # The secret part of the member's card link (/card/<token>/). Anyone with
    # the link can see the card, so it is long and random, and can be renewed.
    card_token = models.CharField(max_length=64, unique=True, null=True, blank=True)
    # The short code this member gives friends ("invite a friend"). Made the
    # first time they open the invite page.
    referral_code = models.CharField(max_length=8, null=True, blank=True)  # noqa: DJ001
    # When the member last opened their notices; newer ones are "new".
    notices_seen_at = models.DateTimeField(null=True, blank=True)

    joined_on = models.DateField(default=timezone.localdate)
    # Where this member came from. Blank on everyone who joined before the
    # gym started being asked, which is why the figures say "not recorded"
    # rather than pretending those were walk-ins.
    joined_because = models.CharField(
        max_length=8, choices=JoinedBecause.choices, blank=True, db_index=True
    )
    invited_by = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.SET_NULL, related_name="invited"
    )
    joined_note = models.CharField(max_length=120, blank=True)
    registered_by = models.ForeignKey(
        Person, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["full_name", "id"]
        constraints = [
            models.UniqueConstraint(fields=["gym", "person"], name="one_member_record_per_gym"),
            models.UniqueConstraint(
                fields=["gym", "referral_code"],
                condition=models.Q(referral_code__isnull=False),
                name="unique_referral_code_per_gym",
            ),
        ]

    def __str__(self):
        return self.full_name

    @property
    def phone(self) -> str:
        return self.person.phone


# Memberships long enough that the gym follows up on renewing them.
RENEWABLE_UNITS = (DurationUnit.MONTH, DurationUnit.YEAR)


class MembershipStatus(models.TextChoices):
    UPCOMING = "upcoming", "Starts later"
    ACTIVE = "active", "Active"
    EXPIRED = "expired", "Expired"
    CANCELLED = "cancelled", "Cancelled"


class Membership(GymOwnedModel):
    """
    One purchase of a package by a member: valid from start_date to end_date.

    It keeps its own copy of the package's name, price and length as they were
    on the day of the sale, so changing the package later does not rewrite history.

    Whether it is active or expired is worked out from the dates each time it is
    asked, so memberships expire by themselves with nothing to run overnight.
    """

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    member = models.ForeignKey(Member, on_delete=models.PROTECT, related_name="memberships")
    package = models.ForeignKey(Package, on_delete=models.PROTECT, related_name="+")

    # Copied from the package at the moment of sale.
    package_name = models.CharField(max_length=80)
    price_rwf = models.PositiveIntegerField()
    duration_count = models.PositiveSmallIntegerField()
    duration_unit = models.CharField(max_length=5, choices=DurationUnit.choices)

    # Which services this membership lets the member use, as the package listed
    # them on the day of the sale. Changing the package later does not take a
    # service away from someone who already paid for it.
    included_services = models.ManyToManyField(
        "members.Service", through="members.MembershipService", related_name="+"
    )

    start_date = models.DateField()
    end_date = models.DateField()  # the last valid day

    sold_by = models.ForeignKey(
        Person, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancelled_by = models.ForeignKey(
        Person, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    cancel_reason = models.CharField(max_length=300, blank=True)

    # True for a membership brought in from the gym's previous records (for
    # example a spreadsheet) rather than sold in this system. It has no invoice
    # and does not count as a sale.
    imported = models.BooleanField(default=False)

    class Meta:
        ordering = ["-start_date", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(end_date__gte=models.F("start_date")),
                name="membership_ends_on_or_after_start",
            ),
        ]

    def __str__(self):
        return f"{self.package_name}: {self.start_date} to {self.end_date}"

    def status_on(self, day) -> str:
        if self.cancelled_at is not None:
            return MembershipStatus.CANCELLED
        if day < self.start_date:
            return MembershipStatus.UPCOMING
        if day > self.end_date:
            return MembershipStatus.EXPIRED
        return MembershipStatus.ACTIVE

    @property
    def status(self) -> str:
        return self.status_on(timezone.localdate())

    @property
    def status_label(self) -> str:
        return MembershipStatus(self.status).label

    @property
    def is_renewable(self) -> bool:
        """
        Whether staff should chase a renewal. Day and week passes are bought
        visit by visit, so they are left out of renewal lists and warnings.
        """
        return self.duration_unit in RENEWABLE_UNITS

    @property
    def days_left(self) -> int:
        """Days remaining including today. Zero or less means it has ended."""
        return (self.end_date - timezone.localdate()).days + 1


class MembershipService(GymOwnedModel):
    """One service a membership lets the member use, copied at the sale."""

    membership = models.ForeignKey(
        Membership, on_delete=models.PROTECT, related_name="service_links"
    )
    service = models.ForeignKey("members.Service", on_delete=models.PROTECT, related_name="+")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["membership", "service"], name="one_service_row_per_membership"
            ),
        ]


class Ticketbook(GymOwnedModel):
    """
    A member's prepaid visits: one purchase of a package counted in visits,
    for example "15 swimming tickets".

    Like a membership it keeps its own copy of the package's name, price and
    rule as they were on the day of the sale. Visits used are never deleted:
    a mistake is corrected by cancelling one use, with a reason.
    """

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    member = models.ForeignKey(Member, on_delete=models.PROTECT, related_name="ticketbooks")
    package = models.ForeignKey(Package, on_delete=models.PROTECT, related_name="+")

    # Copied from the package at the moment of sale.
    package_name = models.CharField(max_length=80)
    price_rwf = models.PositiveIntegerField()
    visits_allowed = models.PositiveSmallIntegerField()

    included_services = models.ManyToManyField(
        "members.Service", through="members.TicketbookService", related_name="+"
    )

    bought_on = models.DateField(default=timezone.localdate)
    # The last day the visits may be used. Empty means they never run out.
    expires_on = models.DateField(null=True, blank=True)

    sold_by = models.ForeignKey(
        Person, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancel_reason = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["-bought_on", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(visits_allowed__gt=0), name="ticketbook_has_visits"
            ),
        ]

    def __str__(self):
        return f"{self.package_name}: {self.visits_left} of {self.visits_allowed} left"

    @property
    def visits_used(self) -> int:
        return self.uses.filter(cancelled_at__isnull=True).count()

    @property
    def visits_left(self) -> int:
        return max(self.visits_allowed - self.visits_used, 0)

    def is_usable_on(self, day) -> bool:
        """Whether a visit may still be taken from this book on that day."""
        if self.cancelled_at is not None or self.visits_left == 0:
            return False
        if self.expires_on is not None and day > self.expires_on:
            return False
        return day >= self.bought_on

    @property
    def expiry_label(self) -> str:
        return "never expires" if self.expires_on is None else f"until {self.expires_on:%d %b %Y}"


class TicketbookService(GymOwnedModel):
    """One service a ticketbook's visits may be spent on, copied at the sale."""

    ticketbook = models.ForeignKey(
        Ticketbook, on_delete=models.PROTECT, related_name="service_links"
    )
    service = models.ForeignKey("members.Service", on_delete=models.PROTECT, related_name="+")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["ticketbook", "service"], name="one_service_row_per_ticketbook"
            ),
        ]


class TicketUse(GymOwnedModel):
    """
    One visit taken from a ticketbook.

    These are never deleted. A use recorded by mistake is cancelled with a
    reason, and the visit goes back to the member.
    """

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    ticketbook = models.ForeignKey(Ticketbook, on_delete=models.PROTECT, related_name="uses")
    service = models.ForeignKey("members.Service", on_delete=models.PROTECT, related_name="+")
    service_name = models.CharField(max_length=80)

    used_on = models.DateField(default=timezone.localdate)
    used_at = models.DateTimeField(default=timezone.now)
    recorded_by = models.ForeignKey(
        Person, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancelled_by = models.ForeignKey(
        Person, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    cancel_reason = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["-used_at", "-id"]
        indexes = [models.Index(fields=["gym", "used_on"])]

    def __str__(self):
        return f"{self.service_name} on {self.used_on}"


class MembershipFreeze(GymOwnedModel):
    """
    A pause in a membership, for example while the member travels or recovers
    from an injury. During a freeze the member may not come in, and the
    membership's end date is moved later by the length of the freeze.
    """

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    membership = models.ForeignKey(Membership, on_delete=models.PROTECT, related_name="freezes")
    start_date = models.DateField()
    end_date = models.DateField()  # the last frozen day
    reason = models.CharField(max_length=300)
    created_by = models.ForeignKey(Person, null=True, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    # Set when the freeze was ended before its planned end.
    ended_early_at = models.DateTimeField(null=True, blank=True)
    # True when it was called off before it began. It is kept as history only.
    cancelled = models.BooleanField(default=False)

    class Meta:
        ordering = ["start_date"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(end_date__gte=models.F("start_date")),
                name="freeze_ends_on_or_after_start",
            ),
        ]

    @property
    def days(self) -> int:
        return (self.end_date - self.start_date).days + 1


class SignUpPay(models.TextChoices):
    """How the person said they would pay when they joined on their phone."""

    MOMO = "momo", "MTN MoMo"
    AIRTEL = "airtel", "Airtel Money"
    DESK = "desk", "At reception"


class SignUpKind(models.TextChoices):
    """What the person who signed up on their phone wants to buy."""

    PACKAGE = "package", "A package"
    DAY_PASS = "day_pass", "A day pass"
    MASSAGE = "massage", "A massage"
    CLASS_PLACE = "class", "A place in a class"


class SignUpStatus(models.TextChoices):
    WAITING = "waiting", "Waiting for payment"
    JOINED = "joined", "Joined"
    DROPPED = "dropped", "Did not come"


class SignUp(GymOwnedModel):
    """
    Somebody who filled in the gym's sign-up page on their own phone.

    Nothing is a membership yet. The person walks to reception, says their
    code, pays, and only then does the receptionist turn this into a member.
    That is the honest order while the system cannot take money itself.
    """

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    code = models.CharField(max_length=4)

    full_name = models.CharField(max_length=150)
    phone = models.CharField(max_length=16)
    gender = models.CharField(max_length=6, choices=Gender.choices, blank=True)
    date_of_birth = models.DateField(null=True, blank=True)
    parent_consent = models.BooleanField(default=False)
    emergency_contact_name = models.CharField(max_length=150, blank=True)
    emergency_contact_phone = models.CharField(max_length=16, blank=True)

    branch = models.ForeignKey(
        "gyms.Branch", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    # What they asked for. A package is the usual case; the others are a day
    # pass (a service, once), a massage at a chosen time, or a class place.
    # The massage and the class live in modules above this one, so they are
    # kept as plain references (their public ids), not links.
    kind = models.CharField(max_length=8, choices=SignUpKind.choices, default=SignUpKind.PACKAGE)
    package = models.ForeignKey(
        Package, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    service = models.ForeignKey(
        "members.Service", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    what_ref = models.UUIDField(null=True, blank=True)  # the massage type or the class session
    who_ref = models.UUIDField(null=True, blank=True)  # the masseuse
    held_on = models.DateField(null=True, blank=True)
    starts_at = models.TimeField(null=True, blank=True)
    # What the desk and the receipt call it, as it was when they signed up.
    package_name = models.CharField(max_length=120)
    price_rwf = models.PositiveIntegerField()

    # Ticked on the form: may the gym send greetings and offers? Birthday
    # messages and promotions only go to people who said yes.
    wants_messages = models.BooleanField(default=False)
    # How they chose to pay, and when they said they had paid by mobile money.
    # Saying so is not a payment: the receptionist checks the gym's own
    # messages and only then takes the money in, as at the desk.
    pay_method = models.CharField(max_length=6, choices=SignUpPay.choices, blank=True)
    says_paid_at = models.DateTimeField(null=True, blank=True)

    # The member whose invite code was on the link this person opened.
    invited_by = models.ForeignKey(
        Member, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    status = models.CharField(
        max_length=7, choices=SignUpStatus.choices, default=SignUpStatus.WAITING
    )
    created_at = models.DateTimeField(auto_now_add=True)
    handled_at = models.DateTimeField(null=True, blank=True)
    handled_by = models.ForeignKey(
        Person, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    member = models.ForeignKey(
        Member, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["gym", "status"])]

    def __str__(self):
        return f"{self.full_name} ({self.code})"


# --- The member's web app: what each gym decides ----------------------------


class SelfCheckIn(models.TextChoices):
    """The ways in. Reception scanning the member always works; the other two are switches."""

    OFF = "off", "Desk only: reception scans the member"
    CARD = "card", "Members scan a printed card on the wall"
    TABLET = "tablet", "Members scan the code on the door tablet"


def new_card_code() -> str:
    return uuid.uuid4().hex


class PortalSettings(GymOwnedModel):
    """
    One row per gym: how members check in, and the numbers behind the streak
    and the invite reward. Every number here is the gym's to change; the
    starting values are only starting values.
    """

    # How a member may check in by themselves, besides reception scanning
    # them (which always works). Both are on unless the gym switches one off.
    card_scan_on = models.BooleanField(default=True)  # a printed card on the wall
    tablet_scan_on = models.BooleanField(default=True)  # the code on the door tablet
    # Whether a member must be near the gym to check in by themselves.
    location_check = models.BooleanField(default=True)
    gym_latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    gym_longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    radius_metres = models.PositiveSmallIntegerField(default=200)
    # Part of the printed card's code. A new value makes every old print useless.
    card_code = models.CharField(max_length=32, default=new_card_code)

    photos_on = models.BooleanField(default=False)

    # How many different days in a week make that week count for the streak.
    streak_visits_per_week = models.PositiveSmallIntegerField(default=1)
    # A reward for a streak: this percentage off one month after this many weeks
    # in a row. Zero percent means the gym gives none.
    streak_reward_percent = models.PositiveSmallIntegerField(default=0)
    streak_reward_weeks = models.PositiveSmallIntegerField(default=4)

    # The discount a member earns when someone they invited pays a full month.
    # Zero means the gym does not run the invite offer.
    referral_percent = models.PositiveSmallIntegerField(default=10)
    # What the invited friend gets off their first month. Zero: nothing.
    friend_percent = models.PositiveSmallIntegerField(default=10)
    # The picture on the Invite page: a photo the gym chose (a small JPEG).
    invite_photo = models.BinaryField(null=True, blank=True)

    # How the gym looks on its joining page and on members' cards: one colour
    # (a dark one, so white text can be read on it) and a logo. Empty: the
    # starting colours. The gym's own photos are GymPhoto rows.
    brand_colour = models.CharField(max_length=7, blank=True)
    logo = models.BinaryField(null=True, blank=True)

    # How members reach and pay the gym from their app. The gym's own phone and
    # mobile money; nothing is connected to a provider.
    contact_phone = models.CharField(max_length=16, blank=True)
    opening_hours = models.CharField(max_length=200, blank=True)
    # What members are told to pay to, in the gym's own words ("MTN MoMo code 123456").
    momo_code = models.CharField(max_length=60, blank=True)
    # The phone dial string that opens the payment, with {amount} where the amount goes.
    # The gym copies it from its own mobile money provider; we do not guess one.
    momo_dial = models.CharField(max_length=60, blank=True)
    # The same for Airtel Money, typed by the gym; empty means no Airtel button.
    airtel_dial = models.CharField(max_length=60, blank=True)
    # The terms and privacy notice a person agrees to when joining. Empty means
    # the short default (members.terms.DEFAULT_TERMS), which the gym can edit.
    terms_text = models.TextField(blank=True)

    # The gym's public page (/g/<short address>/): a few words about the gym, where
    # it is in words, and whether the page is switched on. Hours, phone, map
    # point, photos and logo are the ones above.
    about_text = models.CharField(max_length=500, blank=True)
    street_address = models.CharField(max_length=200, blank=True)
    # Which district of Rwanda the gym is in: how somebody finds it in the community.
    district = models.CharField(max_length=30, blank=True)
    site_on = models.BooleanField(default=False)

    updated_by = models.ForeignKey(
        Person, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["gym"], name="one_portal_settings_per_gym"),
            models.CheckConstraint(
                condition=models.Q(referral_percent__lte=100)
                & models.Q(streak_reward_percent__lte=100)
                & models.Q(friend_percent__lte=100),
                name="portal_percentages_at_most_100",
            ),
        ]


class MemberPhoto(GymOwnedModel):
    """
    The one photo of a member that staff took at registration, with the
    member's agreement. Kept in the database (not on disk) so it is covered by
    the same gym isolation and backups as everything else.
    """

    member = models.OneToOneField(Member, on_delete=models.PROTECT, related_name="photo")
    content = models.BinaryField()
    taken_by = models.ForeignKey(Person, null=True, on_delete=models.PROTECT, related_name="+")
    taken_at = models.DateTimeField(auto_now=True)


class RewardKind(models.TextChoices):
    INVITE = "invite", "A friend they invited joined and paid"
    STREAK = "streak", "Weeks in a row"
    FRIEND = "friend", "Welcome discount for someone who was invited"


class Reward(GymOwnedModel):
    """
    A discount a member has earned: a percentage off one month of membership.

    It is written once, when it is earned, with the percentage the gym was
    giving that day, so changing the gym's setting later never changes what a
    member already earned. Using it is recorded on the invoice it was taken
    off; nothing here is ever deleted.
    """

    member = models.ForeignKey(Member, on_delete=models.PROTECT, related_name="rewards")
    kind = models.CharField(max_length=8, choices=RewardKind.choices)
    percent = models.PositiveSmallIntegerField()
    earned_on = models.DateField(default=timezone.localdate)

    # For an invite reward: the friend whose first paid month earned it. One
    # reward per friend, ever.
    invited = models.ForeignKey(
        Member, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    # For a streak reward: how many weeks in a row, and which streak (the Monday
    # it began), so one streak earns each milestone once.
    streak_weeks = models.PositiveSmallIntegerField(null=True, blank=True)
    streak_began = models.DateField(null=True, blank=True)

    used_on = models.DateField(null=True, blank=True)
    used_invoice_id = models.PositiveIntegerField(null=True, blank=True)
    discount_rwf = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        ordering = ["earned_on", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["gym", "invited"],
                condition=models.Q(kind="invite"),
                name="one_invite_reward_per_friend",
            ),
            models.UniqueConstraint(
                fields=["gym", "member", "streak_weeks", "streak_began"],
                condition=models.Q(kind="streak"),
                name="one_streak_reward_per_milestone",
            ),
            models.UniqueConstraint(
                fields=["gym", "member"],
                condition=models.Q(kind="friend"),
                name="one_welcome_reward_per_member",
            ),
            models.CheckConstraint(
                condition=models.Q(percent__lte=100), name="reward_percent_at_most_100"
            ),
        ]

    @property
    def is_used(self) -> bool:
        return self.used_on is not None


class MemberGoal(GymOwnedModel):
    """A goal a member set for themselves. Never deleted: finished or removed goals stay."""

    member = models.ForeignKey(Member, on_delete=models.PROTECT, related_name="goals")
    text = models.CharField(max_length=200)
    target_date = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    removed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["completed_at", "target_date", "id"]


class Announcement(GymOwnedModel):
    """A note from the gym that every member sees in their notices."""

    text = models.CharField(max_length=300)
    created_by = models.ForeignKey(Person, null=True, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    removed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]


class SupportKind(models.TextChoices):
    HELP = "help", "I need help with my membership"
    QUESTION = "question", "A question"
    PROBLEM = "problem", "Report a problem"
    COMPLAINT = "complaint", "A complaint"
    SUGGESTION = "suggestion", "A suggestion"


class SupportMessage(GymOwnedModel):
    """A message from a member to the gym. It waits on the desk until someone answers it."""

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    member = models.ForeignKey(Member, on_delete=models.PROTECT, related_name="support_messages")
    kind = models.CharField(max_length=10, choices=SupportKind.choices)
    text = models.CharField(max_length=1000)
    created_at = models.DateTimeField(auto_now_add=True)
    handled_at = models.DateTimeField(null=True, blank=True)
    handled_by = models.ForeignKey(Person, null=True, on_delete=models.PROTECT, related_name="+")

    class Meta:
        ordering = ["-created_at"]


class PaymentNotice(GymOwnedModel):
    """
    "I have paid": a member says they sent money to the gym's mobile money.
    Nothing is checked with the provider. The desk looks at the gym's own
    phone and, if the money is there, records the payment, which makes the
    receipt.
    """

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    member = models.ForeignKey(Member, on_delete=models.PROTECT, related_name="payment_notices")
    amount_rwf = models.PositiveIntegerField()
    method = models.CharField(max_length=6)  # "mtn" or "airtel"
    created_at = models.DateTimeField(auto_now_add=True)
    handled_at = models.DateTimeField(null=True, blank=True)
    handled_by = models.ForeignKey(Person, null=True, on_delete=models.PROTECT, related_name="+")

    class Meta:
        ordering = ["-created_at"]


class PhoneChangeRequest(GymOwnedModel):
    """A new phone number a member asked for. Reception confirms it: the phone identifies them."""

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    member = models.ForeignKey(Member, on_delete=models.PROTECT, related_name="phone_requests")
    new_phone = models.CharField(max_length=16)
    created_at = models.DateTimeField(auto_now_add=True)
    handled_at = models.DateTimeField(null=True, blank=True)
    handled_by = models.ForeignKey(Person, null=True, on_delete=models.PROTECT, related_name="+")
    done = models.BooleanField(default=False)  # False and handled: refused

    class Meta:
        ordering = ["-created_at"]


class PhotoChangeRequest(GymOwnedModel):
    """
    A photo the member uploaded of themselves (question 14, decided 2026-12-24).
    It is used only after the desk has checked, face to face, that it is really
    them: the photo is how the desk knows the card is theirs.
    """

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    member = models.ForeignKey(Member, on_delete=models.PROTECT, related_name="photo_requests")
    content = models.BinaryField()
    created_at = models.DateTimeField(auto_now_add=True)
    handled_at = models.DateTimeField(null=True, blank=True)
    handled_by = models.ForeignKey(Person, null=True, on_delete=models.PROTECT, related_name="+")
    done = models.BooleanField(default=False)  # False and handled: refused

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"New photo from {self.member_id}"


class PromotionKind(models.TextChoices):
    PERCENT = "percent", "Percent off"
    AMOUNT = "amount", "Francs off"


class Promotion(GymOwnedModel):
    """
    An offer the gym runs for a while: a percentage or an amount of francs
    off chosen packages (or all of them), for everyone or only for people who
    have never bought anything here. It ends on its own date.

    Never deleted. Stopping one sets `stopped_at`, so every invoice that used
    it still points at what it was. A permanent change of price is not a
    promotion: it is a PriceChange, and the new price simply becomes the price.
    """

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    name = models.CharField(max_length=80)
    kind = models.CharField(max_length=7, choices=PromotionKind.choices)
    # A percentage (1 to 90) or an amount in whole francs, depending on kind.
    value = models.PositiveIntegerField()
    # False: only the packages in PromotionPackage. True: every package.
    all_packages = models.BooleanField(default=False)
    new_joiners_only = models.BooleanField(default=False)
    starts_on = models.DateField()
    ends_on = models.DateField()  # the last day
    stopped_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(Person, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-starts_on", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(ends_on__gte=models.F("starts_on")),
                name="promotion_ends_after_it_starts",
            ),
            models.CheckConstraint(
                condition=models.Q(value__gt=0), name="promotion_value_is_positive"
            ),
        ]

    def __str__(self):
        return self.name

    def runs_on(self, day) -> bool:
        return self.stopped_at is None and self.starts_on <= day <= self.ends_on

    @property
    def value_label(self) -> str:
        if self.kind == PromotionKind.PERCENT:
            return f"{self.value}% off"
        return f"{self.value:,} RWF off"


class PromotionPackage(GymOwnedModel):
    """One package a promotion is for."""

    promotion = models.ForeignKey(Promotion, on_delete=models.PROTECT, related_name="package_links")
    package = models.ForeignKey(Package, on_delete=models.PROTECT, related_name="+")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["promotion", "package"], name="one_row_per_promotion_package"
            ),
        ]


class PriceChange(GymOwnedModel):
    """
    A package's price changing on a date the owner chose, for example 35,000
    becoming 30,000 on the 1st of January.

    Nothing runs overnight: the change is applied the first time anything
    reads the gym's prices on or after that day (apply_due_price_changes), and
    the audit log says so. Sales already made keep the price they were made at.
    """

    package = models.ForeignKey(Package, on_delete=models.PROTECT, related_name="+")
    old_price_rwf = models.PositiveIntegerField(null=True, blank=True)  # set when applied
    new_price_rwf = models.PositiveIntegerField()
    effective_on = models.DateField()
    applied_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(Person, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["effective_on", "id"]


class GymPhoto(GymOwnedModel):
    """
    One of the gym's own photos (up to five), shown on its joining page: the
    first is the cover, the rest a strip to scroll. Kept in the database, like
    member photos, so they share the gym isolation and the backups. Never a
    stock photo: people trust what they will really see when they walk in.
    """

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    content = models.BinaryField()
    uploaded_by = models.ForeignKey(Person, null=True, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "id"]


class MemberDeal(GymOwnedModel):
    """
    A price or perk a partner gives the gym's members, for example a poultry
    company's fair price on chicken. The gym agrees it with the partner and
    writes it here; only members with an active membership see it, with the
    code to show at the partner. The system does not talk to the partner or
    check the code: it is shown, nothing more.
    """

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    partner = models.CharField(max_length=80)
    title = models.CharField(max_length=100)
    details = models.CharField(max_length=300, blank=True)
    code = models.CharField(max_length=30, blank=True)
    valid_until = models.DateField(null=True, blank=True)  # the last day; empty: no end
    stopped_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(Person, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]


class PlatformDeal(models.Model):
    """
    A deal the platform team negotiates with a partner for every gym (decision
    0053), for example a fair price on chicken from a farm. Each gym owner joins
    or declines it; members of a gym that joined see it with the gym's own deals.
    The system shows it; it does not talk to the partner or check codes.
    """

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    partner = models.CharField(max_length=80)
    title = models.CharField(max_length=100)
    details = models.CharField(max_length=300, blank=True)
    code = models.CharField(max_length=30, blank=True)
    valid_until = models.DateField(null=True, blank=True)
    stopped_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(Person, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"{self.partner}: {self.title}"


class PlatformDealChoice(GymOwnedModel):
    """One gym's answer to a platform deal. The latest answer counts; all are kept."""

    deal = models.ForeignKey(PlatformDeal, on_delete=models.PROTECT, related_name="choices")
    joined = models.BooleanField()
    decided_by = models.ForeignKey(Person, on_delete=models.PROTECT, related_name="+")
    decided_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-decided_at", "-id"]

    def __str__(self):
        return f"{self.deal_id}: {'joined' if self.joined else 'declined'}"
