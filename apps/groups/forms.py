"""Group forms for session logging and membership."""
from django import forms
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.programs.models import Program

from .models import Group, GroupSession
from .name_list import MAX_LINES, parse_names


# ---------------------------------------------------------------------------
# 1. GroupForm (ModelForm)
# ---------------------------------------------------------------------------

class GroupForm(forms.ModelForm):
    """Create or edit a group."""

    class Meta:
        model = Group
        fields = ["name", "program", "description"]

    def __init__(self, *args, user_program_ids=None, **kwargs):
        super().__init__(*args, **kwargs)
        # Only offer programs that support group sessions
        qs = Program.objects.filter(
            status="active", service_model__in=["group", "both"],
        )
        if user_program_ids is not None:
            qs = qs.filter(pk__in=user_program_ids)
        self.fields["program"].queryset = qs
        # Access to a group comes from its program: without one, nobody can open it
        self.fields["program"].required = True
        self.fields["program"].empty_label = _("Choose a program")

        # Pre-select when user has exactly one program (BUG-22)
        if not self.is_bound and qs.count() == 1:
            self.initial["program"] = qs.first().pk

    def save(self, commit=True):
        if not self.instance.group_type:
            self.instance.group_type = "group"
        return super().save(commit)


# ---------------------------------------------------------------------------
# 2. SessionLogForm (plain Form -- notes is encrypted, not a model field)
# ---------------------------------------------------------------------------

class SessionLogForm(forms.Form):
    """Quick session log: date, vibe, and optional notes."""

    session_date = forms.DateField(
        widget=forms.DateInput(attrs={"type": "date"}),
        label=_("Session date"),
    )
    group_vibe = forms.ChoiceField(
        choices=GroupSession.GROUP_VIBE_CHOICES,
        required=False,
        label=_("Group vibe"),
    )
    notes = forms.CharField(
        widget=forms.Textarea(attrs={"rows": 3}),
        required=False,
        label=_("Session notes"),
    )
    save_anyway = forms.BooleanField(
        required=False,
        label=_("Yes, there was more than one session that day"),
    )

    def __init__(self, *args, group=None, session=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.group = group
        self.session = session
        self.same_day = False

    def clean_session_date(self):
        session_date = self.cleaned_data["session_date"]
        if session_date > timezone.localdate():
            raise forms.ValidationError(_("The date is in the future."))
        return session_date

    def clean(self):
        cleaned = super().clean()
        session_date = cleaned.get("session_date")
        if session_date and not (self.session and self.session.session_date == session_date):
            others = GroupSession.objects.filter(group=self.group, session_date=session_date)
            if self.session:
                others = others.exclude(pk=self.session.pk)
            self.same_day = others.exists()
            if self.same_day and not cleaned.get("save_anyway"):
                self.add_error("save_anyway", _(
                    "A session is already saved for this day. Tick the box to save another."))
        return cleaned


# ---------------------------------------------------------------------------
# 3. SessionAttendanceForm (dynamic fields per member)
# ---------------------------------------------------------------------------

class SessionAttendanceForm(forms.Form):
    """Dynamic attendance + highlight fields for each group member.

    Creates present_{pk} (BooleanField) and highlight_{pk} (CharField) fields
    for every active membership passed via the ``members`` kwarg.
    """

    def __init__(self, *args, members=None, **kwargs):
        super().__init__(*args, **kwargs)
        self._members = list(members or [])
        for member in self._members:
            self.fields[f"present_{member.pk}"] = forms.BooleanField(
                required=False,
                label=member.display_name,
            )
            self.fields[f"highlight_{member.pk}"] = forms.CharField(
                required=False,
                max_length=500,
                widget=forms.TextInput(attrs={"placeholder": _("Quick observation...")}),
                label=_("Highlight for %(name)s") % {"name": member.display_name},
            )

    def rows(self):
        """Return (membership, present field, highlight field) to print."""
        return [
            (member, self[f"present_{member.pk}"], self[f"highlight_{member.pk}"])
            for member in self._members
        ]

    def get_attendance_data(self):
        """Return list of (membership, present, highlight_notes) tuples."""
        result = []
        for member in self._members:
            present = self.cleaned_data.get(f"present_{member.pk}", False)
            highlight = self.cleaned_data.get(
                f"highlight_{member.pk}", ""
            ).strip()
            result.append((member, present, highlight))
        return result


# ---------------------------------------------------------------------------
# 6. MembershipAddForm (plain Form -- conditional validation)
# ---------------------------------------------------------------------------

class MembershipAddForm(forms.Form):
    """Add a member to a group: either an existing client or a named non-client.

    Validates that exactly one of client_file or member_name is provided,
    and that role is one of the allowed choices.
    """

    ROLE_CHOICES = [
        ("member", _("Member")),
        ("leader", _("Leader")),
    ]

    client_file = forms.IntegerField(
        required=False,
        label=_("Participant"),
    )
    member_name = forms.CharField(
        max_length=255,
        required=False,
        label=_("Name"),
    )
    role = forms.ChoiceField(
        choices=ROLE_CHOICES,
        initial="member",
        label=_("Role"),
    )

    def clean(self):
        cleaned_data = super().clean()
        client_file = cleaned_data.get("client_file")
        member_name = cleaned_data.get("member_name", "").strip()
        # Store the stripped value back
        cleaned_data["member_name"] = member_name

        if client_file and member_name:
            raise forms.ValidationError(
                _("Please select a participant or enter a name, not both.")
            )
        if not client_file and not member_name:
            raise forms.ValidationError(
                _("Please select a participant or enter a name.")
            )
        return cleaned_data


# ---------------------------------------------------------------------------
# 7. NameListForm -- many people at once
# ---------------------------------------------------------------------------

class NameListForm(forms.Form):
    """A pasted list of names, one person on each line."""

    names = forms.CharField(
        label=_("Names, one person on each line"),
        help_text=_(
            "Copy the name columns from a spreadsheet, or type them. "
            "You can add a birth date at the end, such as 2014-03-27."
        ),
        widget=forms.Textarea(attrs={"rows": 10, "autocomplete": "off", "spellcheck": "false"}),
    )
    order = forms.ChoiceField(
        label=_("Which name comes first?"),
        choices=[("first", _("First name")), ("last", _("Last name"))],
        initial="first",
        widget=forms.RadioSelect,
    )

    def clean(self):
        cleaned = super().clean()
        self.rows = []
        if cleaned.get("names") and cleaned.get("order"):
            self.rows = parse_names(cleaned["names"], last_name_first=cleaned["order"] == "last")
            if not self.rows:
                self.add_error("names", _("Enter at least one name."))
            elif len(self.rows) > MAX_LINES:
                self.add_error("names", _("Add up to %(max)d people at a time.") % {"max": MAX_LINES})
        return cleaned
