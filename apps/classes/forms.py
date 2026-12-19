"""Forms for classes and trainers. They collect; the services decide."""

from django import forms
from django.utils.translation import gettext_lazy as _

from apps.classes.models import ClassType, TrainerProfile
from apps.gyms.models import Branch
from apps.members.models import Service

WEEKDAYS = [
    (0, _("Monday")),
    (1, _("Tuesday")),
    (2, _("Wednesday")),
    (3, _("Thursday")),
    (4, _("Friday")),
    (5, _("Saturday")),
    (6, _("Sunday")),
]


class ClassTypeForm(forms.Form):
    name = forms.CharField(label=_("Name"), max_length=80)
    what_to_expect = forms.CharField(
        label=_("What to expect"),
        required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text=_("What happens in the hour, what to bring, who it suits."),
    )
    minutes = forms.IntegerField(label=_("How long (minutes)"), min_value=5, max_value=300)
    places = forms.IntegerField(label=_("Places"), min_value=1, max_value=500)
    service = forms.ModelChoiceField(
        label=_("Price for one session"),
        queryset=Service.objects.none(),
        required=False,
        empty_label=_("The price with the same name as the class"),
        help_text=_(
            "What somebody without a package pays for one session. "
            "The prices come from Packages and services."
        ),
    )

    def __init__(self, *args, gym, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["service"].queryset = Service.objects.for_gym(gym).filter(is_active=True)


class ScheduleForm(forms.Form):
    class_type = forms.ModelChoiceField(
        label=_("Class"), queryset=ClassType.objects.none(), to_field_name="public_id"
    )
    branch = forms.ModelChoiceField(
        label=_("Branch"), queryset=Branch.objects.none(), to_field_name="public_id"
    )
    trainer = forms.ModelChoiceField(
        label=_("Trainer"),
        queryset=TrainerProfile.objects.none(),
        to_field_name="public_id",
        required=False,
        help_text=_("Leave empty until you know who is taking it."),
    )
    first_day = forms.DateField(
        label=_("First day"), widget=forms.DateInput(attrs={"type": "date"})
    )  # prefilled from the calendar with ?day=
    at = forms.TimeField(label=_("Starts at"), widget=forms.TimeInput(attrs={"type": "time"}))
    repeat_weeks = forms.IntegerField(
        label=_("Repeat for how many weeks"),
        min_value=1,
        max_value=12,
        initial=4,
        help_text=_("1 means this day only."),
    )

    def __init__(self, *args, gym, at_branch=None, **kwargs):
        super().__init__(*args, **kwargs)
        from apps.classes import services

        self.fields["class_type"].queryset = services.list_class_types(gym)
        branches = Branch.objects.for_gym(gym).filter(is_active=True)
        self.fields["branch"].queryset = branches
        self.fields["trainer"].queryset = services.list_trainers(gym)
        if at_branch is not None and not self.is_bound:
            self.fields["branch"].initial = at_branch.public_id


class SessionEditForm(forms.Form):
    """Change one class on the timetable. The service decides what is allowed."""

    trainer = forms.ModelChoiceField(
        label=_("Coach"),
        queryset=TrainerProfile.objects.none(),
        to_field_name="public_id",
        required=False,
        empty_label=_("Nobody yet"),
    )
    starts_at = forms.TimeField(
        label=_("Starts at"), widget=forms.TimeInput(attrs={"type": "time"})
    )
    branch = forms.ModelChoiceField(
        label=_("Branch"), queryset=Branch.objects.none(), to_field_name="public_id"
    )
    places = forms.IntegerField(label=_("Places"), min_value=1, max_value=500)
    apply_to = forms.ChoiceField(
        label=_("Apply to"),
        choices=[
            ("one", _("This class only")),
            ("later", _("This class and every later week nobody has booked")),
        ],
        widget=forms.RadioSelect,
        initial="one",
    )

    def __init__(self, *args, gym, **kwargs):
        super().__init__(*args, **kwargs)
        from apps.classes import services

        self.fields["trainer"].queryset = services.list_trainers(gym)
        self.fields["branch"].queryset = Branch.objects.for_gym(gym).filter(is_active=True)


class TrainerForm(forms.Form):
    headline = forms.CharField(
        label=_("One line about them"),
        max_length=120,
        required=False,
        help_text=_("For example: Strength and conditioning."),
    )
    about = forms.CharField(
        label=_("About"), required=False, widget=forms.Textarea(attrs={"rows": 4})
    )
    takes_personal_sessions = forms.BooleanField(
        label=_("Members may book one-to-one sessions"), required=False, initial=True
    )
    gives_massages = forms.BooleanField(
        label=_("This person is a massage therapist"),
        required=False,
        help_text=_(
            "A massage therapist gives massages and nothing else: no classes "
            "and no one-to-one training. Their massages are booked in the "
            "massage diary, under Sessions."
        ),
    )
    is_listed = forms.BooleanField(
        label=_("Show this person to members"), required=False, initial=True
    )

    def clean(self):
        """Two trades, never both. The massage tick wins over the rest."""
        cleaned = super().clean()
        if cleaned.get("gives_massages"):
            cleaned["takes_personal_sessions"] = False
        return cleaned


class HoursForm(forms.Form):
    """One window of free hours. Several are sent at once from the page."""

    weekday = forms.TypedChoiceField(label=_("Day"), choices=WEEKDAYS, coerce=int)
    branch = forms.ModelChoiceField(
        label=_("Branch"), queryset=Branch.objects.none(), to_field_name="public_id"
    )
    starts_at = forms.TimeField(label=_("From"), widget=forms.TimeInput(attrs={"type": "time"}))
    ends_at = forms.TimeField(label=_("To"), widget=forms.TimeInput(attrs={"type": "time"}))

    def __init__(self, *args, gym, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["branch"].queryset = Branch.objects.for_gym(gym).filter(is_active=True)


class ReviewForm(forms.Form):
    stars = forms.TypedChoiceField(
        label=_("Your rating"),
        choices=[(n, f"{'★' * n}{'☆' * (5 - n)}") for n in range(5, 0, -1)],
        coerce=int,
        widget=forms.RadioSelect,
    )
    words = forms.CharField(
        label=_("Anything to add?"),
        required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text=_("Everyone at the gym can read this."),
    )


class NewTrainerForm(forms.Form):
    """
    A trainer the desk is adding. Name and phone are all that is needed to put
    them on the timetable; the rest of their page can be filled in later.
    """

    full_name = forms.CharField(label=_("Full name"), max_length=150)
    phone = forms.CharField(
        label=_("Phone number"),
        max_length=20,
        help_text=_("For example 0788 123 456"),
        widget=forms.TextInput(attrs={"inputmode": "tel"}),
    )
    headline = forms.CharField(
        label=_("What they do"),
        max_length=120,
        required=False,
        help_text=_("For example: Strength and conditioning. Shown to members."),
    )
    gives_massages = forms.BooleanField(
        label=_("This person is a massage therapist"),
        required=False,
        help_text=_(
            "A massage therapist gives massages and nothing else: no classes "
            "and no one-to-one training."
        ),
    )
