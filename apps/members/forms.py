"""
Forms for members and packages.

A form only checks the shape of what was typed (is this a number? a date?).
The business rules (is the name already used? is this phone already a member?)
live in services.py.
"""

import re
from datetime import date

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
        label=_("Date of birth"),
        widget=forms.DateInput(attrs={"type": "date", "data-birth": ""}),
        error_messages={"required": _("Enter the date of birth.")},
    )
    parent_consent = forms.BooleanField(
        label=_("The parent or guardian agrees that they can post in the community"),
        required=False,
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

    @property
    def under_18(self) -> bool:
        """Does the date written in the box make this person under 18? (Shows the tick.)"""
        from apps.members.services import is_under_18

        value = (
            self.data.get("date_of_birth") if self.is_bound else self.initial.get("date_of_birth")
        )
        if isinstance(value, str):
            try:
                value = date.fromisoformat(value)
            except ValueError:
                return False
        return isinstance(value, date) and is_under_18(value)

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


MONTHS = [
    (1, _("January")), (2, _("February")), (3, _("March")), (4, _("April")),
    (5, _("May")), (6, _("June")), (7, _("July")), (8, _("August")),
    (9, _("September")), (10, _("October")), (11, _("November")), (12, _("December")),
]  # fmt: skip


class BirthFields(forms.Form):
    """
    Date of birth, plus the parent's tick for somebody under 18.

    On the pages it is one box where a person types eight numbers (14081995 or
    14/08/1995) on the number keypad (decision 0058). The three old fields (day,
    month, year) are still read when they are sent, by pages that fill them in
    for somebody the gym already knows.

    The date is required: the community needs to know who is under 18. The tick
    is shown only to somebody under 18 and is ignored for anybody else.
    """

    dob = forms.CharField(label=_("Date of birth"), required=False, max_length=20)

    dob_day = forms.TypedChoiceField(label=_("Day"), coerce=int, required=False, empty_value=None)
    dob_month = forms.TypedChoiceField(
        label=_("Month"), coerce=int, required=False, empty_value=None
    )
    dob_year = forms.TypedChoiceField(label=_("Year"), coerce=int, required=False, empty_value=None)
    parent_consent = forms.BooleanField(
        label=_("My parent or guardian agrees that I can post in the community"),
        required=False,
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        today = timezone.localdate()
        self.fields["dob_day"].choices = [("", _("Day"))] + [(d, d) for d in range(1, 32)]
        self.fields["dob_month"].choices = [("", _("Month"))] + MONTHS
        # Newest first, from about ten years old: a person scrolls a short way
        # to their year rather than a long way back from today.
        self.fields["dob_year"].choices = [("", _("Year"))] + [
            (y, y) for y in range(today.year - 10, today.year - 100, -1)
        ]

    def clean_birth(self, cleaned):
        """Fill in cleaned["date_of_birth"] and cleaned["parent_consent"]; add errors if wrong."""
        from apps.members.services import is_under_18

        parts = [cleaned.get("dob_day"), cleaned.get("dob_month"), cleaned.get("dob_year")]
        cleaned["date_of_birth"] = None
        typed = (cleaned.get("dob") or "").strip()
        if typed:
            return self._clean_typed_birth(cleaned, typed)
        if not all(parts):
            self.add_error("dob_year", _("Choose the day, the month and the year."))
        else:
            try:
                born = date(parts[2], parts[1], parts[0])
            except ValueError:
                self.add_error("dob_day", _("That day does not exist in that month."))
            else:
                if born > timezone.localdate():
                    self.add_error("dob_year", _("The date of birth cannot be in the future."))
                cleaned["date_of_birth"] = born
        cleaned["parent_consent"] = bool(cleaned.get("parent_consent")) and is_under_18(
            cleaned["date_of_birth"]
        )
        return cleaned

    def _clean_typed_birth(self, cleaned, typed):
        """Read the one box: 14081995, 14/08/1995 or 14 8 1995 (day, month, year)."""
        from apps.members.services import is_under_18

        pieces = [p for p in re.split(r"\D+", typed) if p]
        if len(pieces) == 1 and len(pieces[0]) in (6, 8):  # 140895 -> the year is too short
            pieces = [pieces[0][:2], pieces[0][2:4], pieces[0][4:]]
        if len(pieces) != 3:
            self.add_error("dob", _("Type the day, month and year, for example 14 08 1995."))
        elif len(pieces[2]) != 4:
            self.add_error("dob", _("Write the year in full, for example 1995."))
        else:
            try:
                born = date(int(pieces[2]), int(pieces[1]), int(pieces[0]))
            except ValueError:
                self.add_error("dob", _("That date does not exist. Check the day and the month."))
            else:
                if born > timezone.localdate():
                    self.add_error("dob", _("The date of birth cannot be in the future."))
                elif born.year < timezone.localdate().year - 110:
                    self.add_error("dob", _("Check the year."))
                else:
                    cleaned["date_of_birth"] = born
        cleaned["parent_consent"] = bool(cleaned.get("parent_consent")) and is_under_18(
            cleaned["date_of_birth"]
        )
        return cleaned

    @property
    def dob_text(self) -> str:
        """What the box shows: what was typed, or the date already known, as 14 / 08 / 1995."""
        if self.is_bound and self.data.get("dob"):
            return self.data.get("dob")
        d = self.data.get("dob_day") if self.is_bound else None
        m = self.data.get("dob_month") if self.is_bound else None
        y = self.data.get("dob_year") if self.is_bound else None
        if d and m and y:
            return f"{int(d):02d} / {int(m):02d} / {y}"
        return ""

    @property
    def under_18(self) -> bool:
        """Does what was typed make this person under 18? (Shows the parent's tick.)"""
        from apps.members.services import is_under_18

        try:
            born = date(
                int(self.data.get("dob_year")),
                int(self.data.get("dob_month")),
                int(self.data.get("dob_day")),
            )
        except (TypeError, ValueError):
            return False
        return is_under_18(born)


class JoinForm(BirthFields):
    """
    The gym's own sign-up page, filled in by the person on their phone, in
    two steps: what you would like, then you and how you will pay.

    Only the name and phone are needed. Gender, date of birth and an emergency
    contact are optional but asked here, so nobody queues at reception to
    give them later.

    The date of birth is three lists (day, month, year), which a phone shows as
    scroll wheels, instead of a calendar that starts at today and makes people
    page back twenty years. There is no branch question: a member may use any
    branch. One agreement only, to the terms and privacy notice; offers are
    the member's own switch in their app, never part of joining.
    """

    full_name = forms.CharField(
        label=_("Full name"),
        max_length=150,
        widget=forms.TextInput(attrs={"autocomplete": "name"}),
    )
    phone = forms.CharField(
        label=_("Phone number"),
        max_length=20,
        widget=forms.TextInput(
            attrs={"inputmode": "tel", "autocomplete": "tel", "placeholder": "07…"}
        ),
    )
    gender = forms.ChoiceField(
        label=_("You are"),
        choices=[(Gender.FEMALE, _("A woman")), (Gender.MALE, _("A man"))],
        widget=forms.RadioSelect,
        required=False,
    )
    emergency_contact_name = forms.CharField(
        label=_("Emergency contact: name"), max_length=150, required=False
    )
    emergency_contact_phone = forms.CharField(
        label=_("Emergency contact: phone"),
        max_length=20,
        required=False,
        widget=forms.TextInput(attrs={"inputmode": "tel"}),
    )
    # What they want: a package, or a day pass for one facility. Exactly one.
    package = forms.ModelChoiceField(
        label=_("Your choice"),
        queryset=Package.objects.none(),
        to_field_name="public_id",
        widget=forms.RadioSelect,
        empty_label=None,
        required=False,
    )
    service = forms.ModelChoiceField(
        label=_("Day pass"),
        queryset=Service.objects.none(),
        to_field_name="public_id",
        widget=forms.RadioSelect,
        empty_label=None,
        required=False,
    )
    # "I'll decide at reception": the receptionist helps them choose and takes
    # the money. Only paid at reception, as there is no price yet.
    later = forms.BooleanField(required=False)
    pay_method = forms.ChoiceField(
        label=_("How will you pay?"),
        choices=[],
        widget=forms.RadioSelect,
        error_messages={"required": _("Choose how you will pay.")},
    )
    agrees = forms.BooleanField(
        label=_("I agree to the terms and privacy notice"),
        required=True,
        error_messages={"required": _("Tick this to join.")},
    )

    def __init__(self, *args, packages=None, day_services=None, pay_methods=(), **kwargs):
        super().__init__(*args, **kwargs)
        if packages is not None:
            self.fields["package"].queryset = packages
        if day_services is not None:
            self.fields["service"].queryset = day_services
        self.fields["pay_method"].choices = list(pay_methods)
        if len(pay_methods) == 1:  # only one way to pay: nothing to choose
            self.fields["pay_method"].initial = pay_methods[0][0]

    def clean(self):
        cleaned = super().clean()
        chosen = [bool(cleaned.get(name)) for name in ("package", "service", "later")]
        if sum(chosen) != 1 and not self.errors.get("package"):
            self.add_error("package", _("Choose what you would like."))
        if cleaned.get("later") and cleaned.get("pay_method") not in ("", None, "desk"):
            self.add_error("pay_method", _("Choosing at reception means paying at reception."))
        return self.clean_birth(cleaned)


class PromotionForm(forms.Form):
    """An offer: so much off, for a while, for some packages, for some people."""

    name = forms.CharField(
        label=_("Name of the offer"),
        max_length=80,
        widget=forms.TextInput(attrs={"placeholder": _("New Year offer")}),
    )
    kind = forms.ChoiceField(
        label=_("How much off"),
        choices=[("percent", _("A percentage")), ("amount", _("An amount in francs"))],
        initial="percent",
    )
    value = forms.CharField(
        label=_("Percentage, or francs"),
        widget=forms.TextInput(attrs={"inputmode": "numeric", "placeholder": "10"}),
    )
    scope = forms.ChoiceField(
        label=_("For which packages"),
        choices=[("all", _("All of them")), ("chosen", _("Only the ones I tick"))],
        initial="all",
        widget=forms.RadioSelect,
    )
    packages = forms.ModelMultipleChoiceField(
        label=_("Packages"),
        queryset=Package.objects.none(),
        to_field_name="public_id",
        widget=forms.CheckboxSelectMultiple,
        required=False,
    )
    who = forms.ChoiceField(
        label=_("For whom"),
        choices=[
            ("everyone", _("Everyone")),
            ("new", _("Only people who never bought anything here")),
        ],
        initial="everyone",
        widget=forms.RadioSelect,
    )
    starts_on = forms.DateField(
        label=_("First day"), widget=forms.DateInput(attrs={"type": "date"})
    )
    ends_on = forms.DateField(label=_("Last day"), widget=forms.DateInput(attrs={"type": "date"}))

    def __init__(self, *args, packages=None, **kwargs):
        super().__init__(*args, **kwargs)
        if packages is not None:
            self.fields["packages"].queryset = packages


class PriceChangeForm(forms.Form):
    """A package's price changing on a date, for good."""

    package = forms.ModelChoiceField(
        label=_("Package"),
        queryset=Package.objects.none(),
        to_field_name="public_id",
        empty_label=None,
    )
    new_price = forms.CharField(
        label=_("New price (RWF)"),
        widget=forms.TextInput(attrs={"inputmode": "numeric", "data-number": ""}),
    )
    effective_on = forms.DateField(
        label=_("From this day"), widget=forms.DateInput(attrs={"type": "date"})
    )

    def __init__(self, *args, packages=None, **kwargs):
        super().__init__(*args, **kwargs)
        if packages is not None:
            self.fields["package"].queryset = packages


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
