"""The short form on the gym's public page for a massage or a class place."""

from django import forms
from django.utils.translation import gettext_lazy as _

from apps.members.forms import BirthFields


class PhoneBookingForm(BirthFields):
    """Name, phone, date of birth, how they will pay, and the terms."""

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
    pay_method = forms.ChoiceField(
        label=_("How will you pay?"),
        choices=[],
        widget=forms.RadioSelect,
        error_messages={"required": _("Choose how you will pay.")},
    )
    agrees = forms.BooleanField(
        label=_("I agree to the terms and privacy notice"),
        error_messages={"required": _("Tick this to continue.")},
    )

    def __init__(self, *args, pay_methods=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["pay_method"].choices = list(pay_methods)
        if len(pay_methods) == 1:
            self.fields["pay_method"].initial = pay_methods[0][0]

    def clean(self):
        return self.clean_birth(super().clean())
