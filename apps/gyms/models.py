import uuid

from django.db import models

from apps.people.models import Person


class Gym(models.Model):
    """
    A gym business using the platform.

    A gym is a "tenant": it owns a set of data (branches, staff and, later,
    members and payments) that no other gym may ever see.
    """

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    name = models.CharField(max_length=150)

    # Switching this off blocks all access to the gym without deleting anything.
    is_active = models.BooleanField(default=True)

    # Do the owner and branch managers also work the reception desk? Empty means
    # "decide for me": yes while the gym has no receptionist, no once it has one.
    managers_work_desk = models.BooleanField(null=True, blank=True, default=None)

    # The short address of the gym's public page (/g/<site_slug>/). Empty until
    # the owner picks one. Lives here, not with the page's settings, because the
    # page is looked up by it before anybody has said which gym is meant.
    site_slug = models.CharField(max_length=40, unique=True, null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class GymOwnedQuerySet(models.QuerySet):
    def for_gym(self, gym):
        """Only the rows that belong to this gym."""
        return self.filter(gym=gym)


class GymOwnedModel(models.Model):
    """
    The base for every table whose rows belong to one gym.

    Rule for the whole project: code that reads gym-owned data always starts
    with `.for_gym(gym)`, for example `Branch.objects.for_gym(request.gym)`.
    """

    gym = models.ForeignKey(Gym, on_delete=models.PROTECT, related_name="+")

    objects = GymOwnedQuerySet.as_manager()

    class Meta:
        abstract = True


class Branch(GymOwnedModel):
    """A location of a gym. Every gym has at least one."""

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    name = models.CharField(max_length=150)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name_plural = "branches"
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(fields=["gym", "name"], name="unique_branch_name_per_gym"),
        ]

    def __str__(self):
        return self.name


class Role(models.TextChoices):
    """
    What somebody does at the gym.

    There was a sales representative here too. It was never finished: it had
    no screens of its own, and signing in as one landed on a page the role was
    then refused. Rather than leave a job nobody could do, it was taken out.
    It comes back when there is sales work for it to do.
    """

    OWNER = "owner", "Owner"
    BRANCH_MANAGER = "branch_manager", "Branch manager"
    RECEPTIONIST = "receptionist", "Receptionist"
    TRAINER = "trainer", "Trainer"


class StaffAssignment(GymOwnedModel):
    """Says that a person works at a gym, and in which role."""

    person = models.ForeignKey(Person, on_delete=models.PROTECT, related_name="staff_assignments")
    role = models.CharField(max_length=20, choices=Role.choices)

    # Empty means the person works across all branches of the gym.
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, null=True, blank=True)

    # Switching this off removes the person's access at once, and keeps the history.
    is_active = models.BooleanField(default=True)

    # The owner can always post in the community as the gym; this lets another
    # staff member do it too, like whoever runs the gym's Instagram.
    can_post_for_gym = models.BooleanField(default=False)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["gym", "person"], name="one_assignment_per_person_per_gym"
            ),
        ]

    def __str__(self):
        return f"{self.person.full_name}: {self.get_role_display()} at {self.gym.name}"

    @property
    def may_post_for_gym(self) -> bool:
        """The owner always may; another staff member only when the owner allowed it."""
        return self.is_active and (self.role == Role.OWNER or self.can_post_for_gym)


class PublicListing(models.Model):
    """
    A gym that switched its public page on, as the "find a gym" list shows it.

    Not gym-owned: the list is read by every member in the country. It holds
    only what the gym's public page already shows to anybody, and is written
    when the page is saved and removed when the page is switched off.
    """

    gym = models.OneToOneField(Gym, on_delete=models.CASCADE, related_name="listing")
    name = models.CharField(max_length=150)
    site_slug = models.CharField(max_length=40)
    district = models.CharField(max_length=30, blank=True)
    street_address = models.CharField(max_length=200, blank=True)
    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name
