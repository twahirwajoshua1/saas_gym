"""
Forms for members and packages.

A form only checks the shape of what was typed (is this a number? a date?).
The business rules (is the name already used? is this phone already a member?)
live in services.py.
"""

from django import forms
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.core.amounts import parse_rwf
from apps.gyms.models import Branch
from apps.members.models import (
    DurationUnit,
    Gender,
    JoinedBecause,
    Member,
    Package,
    PackageKind,
    Service,
)


class PackageForm(forms.Form):
    """
    What the gym sells: which services are included, a rule, and a price.

    The rule is either a length of time (a membership) or a number of visits
    (a ticketbook). The form only checks the shape of what was typed; which
    parts go together is decided in services.py.
    """

    name = forms.CharField(
        label=_("Name"), max_length=80, help_text=_("For example: Gym + swimming, monthly")
    )
    services = forms.ModelMultipleChoiceField(
        label=_("What is included"),
        queryset=Service.objects.none(),
        to_field_name="public_id",
        widget=forms.CheckboxSelectMultiple,
        help_text=_("Tick what the buyer may use."),
    )
    kind = forms.ChoiceField(
        label=_("How it works"),
        choices=[
            (PackageKind.TIME, _("For a length of time, used as often as they like")),
            (PackageKind.COUNT, _("A number of visits")),
        ],
        initial=PackageKind.TIME,
        required=False,
        widget=forms.RadioSelect,
    )
    visit_count = forms.IntegerField(
        label=_("How many visits"),
        min_value=1,
        max_value=999,
        required=False,
    )
    duration_count = forms.IntegerField(
        label=_("Lasts for"), min_value=1, max_value=999, required=False
    )
    duration_unit = forms.ChoiceField(
        label=_("Unit"),
        choices=[
            ("", _("never runs out")),
            (DurationUnit.DAY, _("day(s)")),
            (DurationUnit.WEEK, _("week(s)")),
            (DurationUnit.MONTH, _("month(s)")),
            (DurationUnit.YEAR, _("year(s)")),
        ],
        initial=DurationUnit.MONTH,
        required=False,
    )
    price_rwf = forms.CharField(
        label=_("Price (RWF)"),
        max_length=15,
        widget=forms.TextInput(attrs={"inputmode": "numeric", "data-number": ""}),
    )
    is_trial = forms.BooleanField(
        label=_("This is a trial pass"),
        required=False,
        help_text=_(
            "A short way in for someone who has never been. "
            "The gym can then see how many of them went on to buy."
        ),
    )

    # One question instead of four boxes: "How long is it valid?". Each answer
    # stands for a rule (time or visits, and a length). The older fields above
    # stay underneath, filled in from this answer.
    valid_for = forms.ChoiceField(
        label=_("How long is it valid?"),
        choices=[],
        required=False,
    )
    runs_out = forms.ChoiceField(
        label=_("Unused visits run out after"),
        choices=[
            ("", _("Never")),
            ("1-month", _("1 month")),
            ("3-month", _("3 months")),
            ("6-month", _("6 months")),
            ("1-year", _("1 year")),
        ],
        required=False,
    )

    field_order = [
        "name",
        "services",
        "valid_for",
        "runs_out",
        "kind",
        "visit_count",
        "duration_count",
        "duration_unit",
        "price_rwf",
        "is_trial",
    ]

    LENGTHS = [
        ("1-day", _("1 day")),
        ("3-day", _("3 days")),
        ("1-week", _("1 week")),
        ("2-week", _("2 weeks")),
        ("1-month", _("1 month")),
        ("3-month", _("3 months")),
        ("6-month", _("6 months")),
        ("1-year", _("1 year")),
    ]

    def __init__(self, *args, gym=None, **kwargs):
        super().__init__(*args, **kwargs)
        choices = [*self.LENGTHS, ("visits", _("A number of visits (tickets)"))]
        # A package saved with another length (say 2 months) keeps it as a choice.
        current = self.initial.get("valid_for")
        if current and current not in dict(choices):
            count, unit = current.split("-")
            choices.insert(0, (current, f"{count} {DurationUnit(unit).label.lower()}"))
        self.fields["valid_for"].choices = choices
        self.fields["valid_for"].initial = current or "1-month"
        if gym is None:
            return
        on_sale = Service.objects.for_gym(gym).filter(is_active=True)
        self.fields["services"].queryset = on_sale
        # A gym that has not listed its services yet has nothing to tick.
        self.fields["services"].required = on_sale.exists()

    def clean_kind(self):
        return self.cleaned_data["kind"] or PackageKind.TIME

    def clean(self):
        cleaned = super().clean()
        answer = cleaned.pop("valid_for", "")
        runs_out = cleaned.pop("runs_out", "")
        if answer == "visits":
            if not cleaned.get("visit_count"):
                self.add_error("visit_count", _("How many visits does it give?"))
            cleaned["kind"] = PackageKind.COUNT
            if runs_out:
                count, unit = runs_out.split("-")
                cleaned["duration_count"], cleaned["duration_unit"] = int(count), unit
            else:
                cleaned["duration_count"], cleaned["duration_unit"] = None, ""
        elif answer:
            count, unit = answer.split("-")
            cleaned["kind"] = PackageKind.TIME
            cleaned["duration_count"], cleaned["duration_unit"] = int(count), unit
            cleaned["visit_count"] = None
        return cleaned

    def clean_services(self):
        # Nothing ticked, because the gym lists no services: the package
        # includes whatever the gym sells.
        return list(self.cleaned_data["services"]) or None

    def clean_price_rwf(self):
        # People type prices as "30,000", "30 000" or "30000". All mean the same.
        amount = parse_rwf(self.cleaned_data["price_rwf"])
        if amount is None:
            raise forms.ValidationError(_("Enter the price as a whole number of francs."))
        return amount


class MemberForm(forms.Form):
    full_name = forms.CharField(label=_("Full name"), max_length=150)
    phone = forms.CharField(
        label=_("Phone number"),
        max_length=20,
        help_text=_("For example 0788 123 456"),
        widget=forms.TextInput(attrs={"inputmode": "tel", "autocomplete": "off"}),
    )
    branch = forms.ModelChoiceField(
        label=_("Signed up at"),
        queryset=Branch.objects.none(),
        to_field_name="public_id",
    )
    gender = forms.ChoiceField(
        label=_("Gender"), required=False, choices=[("", "—"), *Gender.choices]
    )
    date_of_birth = forms.DateField(
        label=_("Date of birth"), required=False, widget=forms.DateInput(attrs={"type": "date"})
    )
    emergency_contact_name = forms.CharField(
        label=_("Emergency contact"), max_length=150, required=False
    )
    emergency_contact_phone = forms.CharField(
        label=_("Emergency phone"),
        max_length=20,
        required=False,
        widget=forms.TextInput(attrs={"inputmode": "tel"}),
    )
    notes = forms.CharField(
        label=_("Notes"), required=False, widget=forms.Textarea(attrs={"rows": 2})
    )
    joined_because = forms.ChoiceField(
        label=_("How did they hear about us?"),
        required=False,
        choices=[("", "—"), *JoinedBecause.choices],
    )
    invited_by = forms.ModelChoiceField(
        label=_("Invited by"),
        required=False,
        queryset=Member.objects.none(),
        to_field_name="public_id",
        empty_label=_("— the member who brought them —"),
    )
    joined_note = forms.CharField(
        label=_("Which coach, company or campaign"), max_length=120, required=False
    )

    def __init__(self, *args, gym, editing=False, at_branch=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["invited_by"].queryset = Member.objects.for_gym(gym).order_by("full_name")
        if editing:
            # Asked once, when they are written down. Changing it later would
            # quietly rewrite what the gym learned about its own month.
            for field in ("joined_because", "invited_by", "joined_note"):
                del self.fields[field]
        branches = Branch.objects.for_gym(gym).filter(is_active=True)
        self.fields["branch"].queryset = branches
        if at_branch is not None and not self.is_bound:
            # The desk's own branch, so staff do not answer a question they
            # already know the answer to. It is still theirs to change.
            self.fields["branch"].initial = at_branch.public_id
        self.single_branch = branches.count() == 1
        if self.single_branch:
            # Nothing to choose, so the question is not asked.
            del self.fields["branch"]
        if editing:
            # The phone number identifies the person and is not changed here.
            del self.fields["phone"]


class ExtendForm(forms.Form):
    days = forms.IntegerField(label=_("Add days"), min_value=1, max_value=365)
    reason = forms.CharField(
        label=_("Reason"),
        max_length=300,
        help_text=_("For example: the gym was closed for repairs."),
    )


class FreezeForm(forms.Form):
    start = forms.DateField(label=_("Freeze from"), widget=forms.DateInput(attrs={"type": "date"}))
    days = forms.IntegerField(label=_("For how many days"), min_value=1, max_value=90)
    reason = forms.CharField(
        label=_("Reason"), max_length=300, help_text=_("For example: travelling, or an injury.")
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["start"].initial = timezone.localdate()


class ServiceForm(forms.Form):
    name = forms.CharField(label=_("Name"), max_length=80, help_text=_("For example: Sauna"))
    price_rwf = forms.CharField(
        label=_("Price for one session (RWF)"),
        max_length=15,
        help_text=_("What a member pays for one use. Company contracts set their own prices."),
        widget=forms.TextInput(attrs={"inputmode": "numeric", "data-number": ""}),
    )

    def clean_price_rwf(self):
        amount = parse_rwf(self.cleaned_data["price_rwf"])
        if amount is None:
            raise forms.ValidationError(_("Enter the price as a whole number of francs."))
        return amount


class JoinForm(forms.Form):
    """
    The gym's own sign-up page, filled in by the person on their phone.

    Two agreements, kept apart on purpose: one is needed to run the
    membership, the other is a choice about being sent greetings and offers.
    """

    full_name = forms.CharField(label=_("Full name"), max_length=150)
    phone = forms.CharField(
        label=_("Phone number"),
        max_length=20,
        help_text=_("For example 0788 123 456"),
        widget=forms.TextInput(attrs={"inputmode": "tel", "autocomplete": "tel"}),
    )
    gender = forms.ChoiceField(
        label=_("Gender"),
        choices=[("", _("Prefer not to say"))] + list(Gender.choices),
        required=False,
    )
    date_of_birth = forms.DateField(
        label=_("Date of birth"),
        required=False,
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    emergency_contact_name = forms.CharField(
        label=_("Emergency contact: name"), max_length=150, required=False
    )
    emergency_contact_phone = forms.CharField(
        label=_("Emergency contact: phone"), max_length=20, required=False
    )
    branch = forms.ModelChoiceField(
        label=_("Which one will you use?"),
        queryset=Branch.objects.none(),
        to_field_name="public_id",
        required=False,
        empty_label=None,
    )
    package = forms.ModelChoiceField(
        label=_("Choose a package"),
        queryset=Package.objects.none(),
        to_field_name="public_id",
        widget=forms.RadioSelect,
        empty_label=None,
    )
    agrees = forms.BooleanField(
        label=_(
            "I agree that my details are only kept by this gym, and only used for my membership."
        ),
        required=True,
    )
    wants_messages = forms.BooleanField(
        label=_("Send me birthday greetings and offers on WhatsApp or SMS."),
        required=False,
    )

    def __init__(self, *args, packages=None, branches=None, **kwargs):
        super().__init__(*args, **kwargs)
        if packages is not None:
            self.fields["package"].queryset = packages
        if branches is not None:
            self.fields["branch"].queryset = branches
            # One place to train is not a question worth asking.
            many = len(branches) > 1
            self.fields["branch"].required = many
            if not many:
                del self.fields["branch"]

    def clean_date_of_birth(self):
        born = self.cleaned_data["date_of_birth"]
        if born and born > timezone.localdate():
            raise forms.ValidationError(_("The date of birth cannot be in the future."))
        return born


class PhoneChangeForm(forms.Form):
    phone = forms.CharField(
        label=_("New phone number"),
        max_length=20,
        help_text=_("For example 0788 123 456"),
        widget=forms.TextInput(attrs={"inputmode": "tel", "autocomplete": "off"}),
    )


class UndoTicketForm(forms.Form):
    reason = forms.CharField(
        label=_("Why is this visit being put back?"),
        max_length=300,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text=_("For example: ticked against the wrong member, or the wrong service."),
    )
