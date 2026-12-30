"""Forms for the Standard Codes page."""
from django import forms
from django.utils.translation import gettext_lazy as _

from .models import CidsCodeList
from .standard_codes import CODE_LISTS, LISTS_FOR


class CodeFilterForm(forms.Form):
    """What to show: a kind of item, and one of the lists that suit it."""

    kind = forms.ChoiceField(choices=[(kind, kind) for kind in LISTS_FOR])
    list = forms.ChoiceField(choices=[(name, name) for name in CODE_LISTS], required=False)
    uncoded = forms.BooleanField(required=False)

    def clean(self):
        cleaned = super().clean()
        allowed = LISTS_FOR.get(cleaned.get("kind"), [])
        if allowed and cleaned.get("list") not in allowed:
            cleaned["list"] = allowed[0]
        return cleaned


class CodePickForm(forms.Form):
    """A code picked by a person. It must be in the list."""

    code = forms.CharField(max_length=100, label=_("Code"))

    def __init__(self, *args, list_name, **kwargs):
        super().__init__(*args, **kwargs)
        self.list_name = list_name

    def clean_code(self):
        entry = CidsCodeList.objects.filter(
            list_name=self.list_name, code__iexact=self.cleaned_data["code"],
        ).first()
        if entry is None:
            raise forms.ValidationError(_("That code is not in this list."))
        return entry
