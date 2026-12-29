"""Survey forms for validation."""
from django import forms
from django.core.validators import FileExtensionValidator
from django.utils.translation import gettext_lazy as _

from .models import Survey, SurveyQuestion, SurveySection


class SurveyForm(forms.ModelForm):
    """Form for creating/editing a survey."""

    class Meta:
        model = Survey
        fields = [
            "name", "name_fr", "description", "description_fr", "source",
            "consent_text", "consent_text_fr",
            "is_anonymous", "portal_visible",
        ]
        widgets = {
            "description": forms.Textarea(attrs={"rows": 3}),
            "description_fr": forms.Textarea(attrs={"rows": 3}),
            "consent_text": forms.Textarea(attrs={"rows": 4}),
            "consent_text_fr": forms.Textarea(attrs={"rows": 4}),
        }
        labels = {
            "name": _("Survey name"),
            "name_fr": _("Survey name (French)"),
            "description": _("Description"),
            "description_fr": _("Description (French)"),
            "source": _("Source or citation (optional)"),
            "consent_text": _("Consent text (shown before the survey begins)"),
            "consent_text_fr": _("Consent text — French"),
            "is_anonymous": _("Anonymous survey"),
            "portal_visible": _("Visible in participant portal"),
        }
        help_texts = {
            "is_anonymous": _(
                "If checked, responses are never linked to a participant file."
            ),
            "portal_visible": _(
                "Uncheck to hide this survey from the participant portal."
            ),
            "source": _(
                "If this entire survey comes from a single validated instrument, "
                "note it here. E.g., PHQ-9 (Kroenke et al., 2001). "
                "For composite surveys, add citations per section instead."
            ),
            "consent_text": _(
                "If provided, respondents must agree to this text before"
                "they can see the survey questions. Leave blank to skip "
                "the consent step. Good consent text explains: what data "
                "is collected, how it will be used, and whether responses "
                "are anonymous."
            ),
            "consent_text_fr": _(
                "French version of the consent text. If left blank, the "
                "English text will be used for French respondents."
            ),
        }


class SurveySectionForm(forms.ModelForm):
    """Form for a survey section."""

    class Meta:
        model = SurveySection
        fields = [
            "title", "title_fr", "instructions", "instructions_fr", "source",
            "sort_order", "page_break", "skip_for_identified",
        ]
        widgets = {
            "instructions": forms.Textarea(attrs={"rows": 2}),
            "instructions_fr": forms.Textarea(attrs={"rows": 2}),
        }
        labels = {
            "title": _("Section title"),
            "title_fr": _("Section title (French)"),
            "instructions": _("Instructions"),
            "instructions_fr": _("Instructions (French)"),
            "source": _("Source or citation"),
            "sort_order": _("Display order"),
            "page_break": _("Start new page"),
            "skip_for_identified": _("Skip for identified participants"),
        }
        help_texts = {
            "skip_for_identified": _(
                "Check this for demographics sections. When the survey is "
                "assigned to a participant or entered by staff, this section "
                "will be hidden — that data is already on file."
            ),
            "source": _(
                "Where these questions come from, if adapted from a published "
                "instrument. E.g., WHO-5 (WHO, 1998)."
            ),
        }


class SurveyQuestionForm(forms.ModelForm):
    """Form for a survey question."""

    class Meta:
        model = SurveyQuestion
        fields = [
            "question_text", "question_text_fr", "question_type",
            "sort_order", "required", "options_json", "min_value", "max_value",
        ]
        widgets = {
            "options_json": forms.HiddenInput(),
        }
        labels = {
            "question_text": _("Question"),
            "question_text_fr": _("Question (French)"),
            "question_type": _("Question type"),
            "sort_order": _("Display order"),
            "required": _("Required"),
            "min_value": _("Minimum value"),
            "max_value": _("Maximum value"),
        }
        help_texts = {
            "min_value": _("For rating scales only."),
            "max_value": _("For rating scales only."),
        }


class ManualAssignmentForm(forms.Form):
    """Form for staff to manually assign a survey to a participant."""

    survey = forms.ModelChoiceField(
        queryset=Survey.objects.filter(status="active"),
        label=_("Survey"),
        empty_label=_("— Select a survey —"),
    )
    due_date = forms.DateField(
        required=False,
        widget=forms.DateInput(attrs={"type": "date"}),
        label=_("Due date (optional)"),
    )


class CSVImportForm(forms.Form):
    """Form for uploading a survey via CSV."""

    csv_file = forms.FileField(
        label=_("CSV file"),
        validators=[FileExtensionValidator(allowed_extensions=["csv"])],
    )

    def clean_csv_file(self):
        csv_file = self.cleaned_data["csv_file"]
        if csv_file.size > 1024 * 1024:  # 1MB limit
            raise forms.ValidationError(_("File too large. Maximum size is 1MB."))
        return csv_file
    survey_name = forms.CharField(max_length=255, label=_("Survey name"))
    survey_name_fr = forms.CharField(
        max_length=255, required=False, label=_("Survey name (French)"),
    )
    survey_source = forms.CharField(
        max_length=500, required=False, label=_("Source or citation (optional)"),
        help_text=_(
            "If this entire survey comes from a single instrument, "
            "note it here. E.g., PHQ-9 (Kroenke et al., 2001)."
        ),
    )
