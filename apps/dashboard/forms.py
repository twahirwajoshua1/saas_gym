"""The filters above the report."""

from datetime import date, timedelta

from django import forms
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

# A report may not cover more than this, so one click cannot read years of
# check-ins into memory.
MAX_DAYS = 400


class ReportFilterForm(forms.Form):
    """
    From when to when, whose name, and (where the gym has contracts) which
    company. Everything is optional: left empty, the report covers this month.
    """

    start = forms.DateField(
        required=False,
        label=_("From"),
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    end = forms.DateField(
        required=False,
        label=_("To"),
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    name = forms.CharField(
        required=False,
        label=_("Member"),
        max_length=80,
        widget=forms.TextInput(attrs={"placeholder": _("Part of a name")}),
    )

    def __init__(self, *args, companies=None, today: date | None = None, **kwargs):
        super().__init__(*args, **kwargs)
        self.today = today or timezone.localdate()
        self.shortened = False
        if companies is not None:
            self.fields["company"] = forms.ModelChoiceField(
                queryset=companies,
                required=False,
                label=_("Company"),
                empty_label=_("All companies"),
            )

    def clean(self):
        cleaned = super().clean()
        start = cleaned.get("start") or self.today.replace(day=1)
        end = cleaned.get("end") or self.today
        if start > end:
            start, end = end, start
        if (end - start).days > MAX_DAYS:
            # Asking for ten years of check-ins would read them all into
            # memory. The page says when it has shortened the stretch.
            start = end - timedelta(days=MAX_DAYS)
            self.shortened = True
        cleaned["start"], cleaned["end"] = start, end
        return cleaned

    def window(self) -> tuple[date, date]:
        """The days the report covers, whatever was typed (or not typed)."""
        if self.is_valid():
            return self.cleaned_data["start"], self.cleaned_data["end"]
        return self.today.replace(day=1), self.today
