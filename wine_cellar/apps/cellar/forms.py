from django import forms
from django.utils.translation import gettext_lazy as _

from wine_cellar.apps.cellar.models import Cellar, CellarInvitation, CellarMembership


class CellarForm(forms.ModelForm):
    class Meta:
        model = Cellar
        fields = ["name", "currency"]
        help_texts = {
            "currency": _("Prices of bottles in this cellar are shown in it."),
        }


class CellarCreateForm(CellarForm):
    with_storage = forms.BooleanField(
        required=False,
        initial=True,
        label=_("Create a default storage"),
        help_text=_(
            "Leave unchecked for a cellar that only shares wine records, while"
            " every member keeps their bottles in their own cellar."
        ),
    )


class InvitationForm(forms.ModelForm):
    class Meta:
        model = CellarInvitation
        fields = ["email"]


class MembershipSettingsForm(forms.ModelForm):
    class Meta:
        model = CellarMembership
        fields = ["notifications"]
