"""Forms for AI-powered HTMX endpoints."""
from django import forms

from apps.programs.access import get_accessible_programs
from apps.programs.models import Program


class TargetSuggestForm(forms.Form):
    """The participant's words, for a goal draft."""

    participant_words = forms.CharField(max_length=1000)
    client_id = forms.IntegerField()


class OutcomeInsightsForm(forms.Form):
    """The program and period to summarise, limited to the user's programs."""

    program_id = forms.ModelChoiceField(queryset=Program.objects.none())
    date_from = forms.DateField()
    date_to = forms.DateField()

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["program_id"].queryset = get_accessible_programs(user)
