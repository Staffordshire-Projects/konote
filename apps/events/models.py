"""Events and alerts for client timelines."""
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils.translation import gettext_lazy as _

from konote.encryption import DecryptionError, decrypt_field, encrypt_field
from konote.fields import EncryptedCharField


class SRECategory(models.Model):
    """Serious Reportable Event category — predefined list, configurable per agency.

    Canadian nonprofits in housing, mental health, addictions, and youth services
    must track and report critical incidents. Categories follow MCCSS, PHIPA,
    and OHSA requirements.
    """

    SEVERITY_CHOICES = [
        (1, _("Level 1 — Immediate")),
        (2, _("Level 2 — Within 24 hours")),
        (3, _("Level 3 — Within 7 days")),
    ]

    name = models.CharField(max_length=100)
    name_fr = models.CharField(max_length=100, blank=True, default="", help_text=_("French name"))
    description = models.TextField(blank=True)
    description_fr = models.TextField(blank=True, default="", help_text=_("French description"))
    severity = models.IntegerField(
        choices=SEVERITY_CHOICES,
        default=2,
    )
    is_active = models.BooleanField(default=True)
    display_order = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = "events"
        db_table = "sre_categories"
        ordering = ["display_order", "name"]
        verbose_name = _("SRE category")
        verbose_name_plural = _("SRE categories")

    def get_translated_name(self):
        """Return the French name if the active language is French and a translation exists."""
        from django.utils.translation import get_language
        if get_language() == "fr" and self.name_fr:
            return self.name_fr
        return self.name

    def get_translated_description(self):
        """Return the French description if the active language is French and a translation exists."""
        from django.utils.translation import get_language
        if get_language() == "fr" and self.description_fr:
            return self.description_fr
        return self.description

    def __str__(self):
        return self.get_translated_name()


class EventType(models.Model):
    """Categorises events (e.g., 'Intake', 'Discharge', 'Crisis')."""

    name = models.CharField(max_length=255)
    description = models.TextField(default="", blank=True)
    colour_hex = models.CharField(max_length=7, default="#6B7280")
    owning_program = models.ForeignKey(
        "programs.Program", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="event_types",
        help_text="Program that owns this event type. Null = global (admin-created).",
    )
    status = models.CharField(
        max_length=20, default="active",
        choices=[("active", "Active"), ("archived", "Archived")],
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = "events"
        db_table = "event_types"
        ordering = ["name"]

    def __str__(self):
        return self.name


class Event(models.Model):
    """A significant event in a client's journey."""

    client_file = models.ForeignKey("clients.ClientFile", on_delete=models.CASCADE, related_name="events")
    # Title and description are encrypted at rest (they can hold sensitive
    # details about a participant). Use the .title / .description properties.
    _title_encrypted = models.BinaryField(default=b"", blank=True)
    _description_encrypted = models.BinaryField(default=b"", blank=True)
    start_timestamp = models.DateTimeField()
    end_timestamp = models.DateTimeField(null=True, blank=True)
    all_day = models.BooleanField(default=False, help_text="If true, only the date is stored; time is ignored.")
    event_type = models.ForeignKey(EventType, on_delete=models.SET_NULL, null=True, blank=True)
    related_note = models.ForeignKey("notes.ProgressNote", on_delete=models.SET_NULL, null=True, blank=True)
    author_program = models.ForeignKey("programs.Program", on_delete=models.SET_NULL, null=True, blank=True)
    status = models.CharField(max_length=20, default="default")
    backdate = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    # --- Serious Reportable Event (SRE) fields ---
    is_sre = models.BooleanField(
        default=False,
        verbose_name=_("Serious Reportable Event"),
        help_text=_("Flag this event as a Serious Reportable Event (SRE)."),
    )
    sre_category = models.ForeignKey(
        SRECategory,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="events",
        verbose_name=_("SRE category"),
    )
    sre_flagged_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="sre_flagged_events",
        verbose_name=_("Flagged by"),
    )
    sre_flagged_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name=_("Flagged at"),
    )
    sre_notifications_sent = models.BooleanField(
        default=False,
        verbose_name=_("SRE notifications sent"),
    )

    class Meta:
        app_label = "events"
        db_table = "events"
        ordering = ["-start_timestamp"]

    def clean(self):
        """Validate SRE fields: category is required when flagged as SRE."""
        super().clean()
        if self.is_sre and not self.sre_category_id:
            raise ValidationError({
                "sre_category": _("An SRE category is required when flagging an event as a Serious Reportable Event."),
            })


    @property
    def title(self):
        try:
            return decrypt_field(self._title_encrypted)
        except DecryptionError:
            return "[DECRYPTION ERROR]"

    @title.setter
    def title(self, value):
        self._title_encrypted = encrypt_field(value, self._title_encrypted)

    @property
    def description(self):
        try:
            return decrypt_field(self._description_encrypted)
        except DecryptionError:
            return "[DECRYPTION ERROR]"

    @description.setter
    def description(self, value):
        self._description_encrypted = encrypt_field(value, self._description_encrypted)

    def __str__(self):
        # Use title if available, otherwise event type, otherwise generic
        label = self.title or (self.event_type.name if self.event_type else "Event")
        date_str = self.start_timestamp.strftime("%Y-%m-%d") if self.start_timestamp else "(no date)"
        return f"{label} - {date_str}"


class Alert(models.Model):
    """An alert attached to a client file (e.g., safety concerns)."""

    STATUS_CHOICES = [
        ("default", _("Active")),
        ("cancelled", _("Cancelled")),
    ]

    client_file = models.ForeignKey("clients.ClientFile", on_delete=models.CASCADE, related_name="alerts")
    # Alert text and cancellation reason are encrypted at rest (safety
    # alerts often describe domestic violence or other risks).
    _content_encrypted = models.BinaryField(default=b"", blank=True)
    status = models.CharField(max_length=20, default="default", choices=STATUS_CHOICES)
    _status_reason_encrypted = models.BinaryField(default=b"", blank=True)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    author_program = models.ForeignKey("programs.Program", on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        app_label = "events"
        db_table = "alerts"
        ordering = ["-created_at"]


    @property
    def content(self):
        try:
            return decrypt_field(self._content_encrypted)
        except DecryptionError:
            return "[DECRYPTION ERROR]"

    @content.setter
    def content(self, value):
        self._content_encrypted = encrypt_field(value, self._content_encrypted)

    @property
    def status_reason(self):
        try:
            return decrypt_field(self._status_reason_encrypted)
        except DecryptionError:
            return "[DECRYPTION ERROR]"

    @status_reason.setter
    def status_reason(self, value):
        self._status_reason_encrypted = encrypt_field(value, self._status_reason_encrypted)

    def __str__(self):
        date_str = self.created_at.strftime("%Y-%m-%d") if self.created_at else "(no date)"
        content = self.content
        preview = content.strip()[:40] if content else ""
        if len(content.strip()) > 40:
            preview += "…"
        if preview:
            return f"Alert - {date_str}: {preview}"
        return f"Alert - {date_str}"


class AlertCancellationRecommendation(models.Model):
    """Staff recommendation to cancel an alert, requiring PM review.

    DV safety: two-person rule. Staff cannot unilaterally cancel safety alerts.
    Staff submits an assessment; PM reviews and approves (cancels alert) or
    rejects (adds note, alert stays active). Staff can re-recommend after
    rejection.
    """

    STATUS_CHOICES = [
        ("pending", _("Pending Review")),
        ("approved", _("Approved")),
        ("rejected", _("Rejected")),
    ]

    alert = models.ForeignKey(
        Alert,
        on_delete=models.CASCADE,
        related_name="cancellation_recommendations",
    )
    recommended_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="alert_cancel_recommendations",
    )
    # Staff assessment of why this alert should be cancelled (encrypted).
    _assessment_encrypted = models.BinaryField(default=b"", blank=True)
    status = models.CharField(
        max_length=20,
        default="pending",
        choices=STATUS_CHOICES,
    )
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="alert_cancel_reviews",
    )
    # PM note when approving or rejecting (encrypted).
    _review_note_encrypted = models.BinaryField(default=b"", blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        app_label = "events"
        db_table = "alert_cancellation_recommendations"
        ordering = ["-created_at"]


    @property
    def assessment(self):
        try:
            return decrypt_field(self._assessment_encrypted)
        except DecryptionError:
            return "[DECRYPTION ERROR]"

    @assessment.setter
    def assessment(self, value):
        self._assessment_encrypted = encrypt_field(value, self._assessment_encrypted)

    @property
    def review_note(self):
        try:
            return decrypt_field(self._review_note_encrypted)
        except DecryptionError:
            return "[DECRYPTION ERROR]"

    @review_note.setter
    def review_note(self, value):
        self._review_note_encrypted = encrypt_field(value, self._review_note_encrypted)

    def __str__(self):
        return f"Cancel recommendation for Alert #{self.alert_id} ({self.status})"


class Meeting(models.Model):
    """A scheduled meeting with a client — separate from Event to keep Event clean.

    OneToOneField to Event means every meeting IS an event on the timeline,
    but nullable meeting-specific fields (location, duration, reminder status)
    don't pollute the Event model.
    """

    event = models.OneToOneField(Event, on_delete=models.CASCADE, related_name="meeting")
    location = EncryptedCharField(max_length=255, blank=True)
    duration_minutes = models.PositiveIntegerField(null=True, blank=True)
    status = models.CharField(
        max_length=20,
        choices=[
            ("scheduled", "Scheduled"),
            ("completed", "Completed"),
            ("cancelled", "Cancelled"),
            ("no_show", "No Show"),
        ],
        default="scheduled",
    )
    attendees = models.ManyToManyField(
        settings.AUTH_USER_MODEL, blank=True, related_name="meetings"
    )
    reminder_sent = models.BooleanField(default=False)
    reminder_status = models.CharField(
        max_length=15,
        choices=[
            ("not_sent", "Not Sent"),
            ("sent", "Sent"),
            ("failed", "Failed"),
            ("blocked", "Blocked"),
            ("no_consent", "No Consent"),
            ("no_phone", "No Phone"),
        ],
        default="not_sent",
    )
    reminder_status_reason = EncryptedCharField(max_length=255, blank=True)

    class Meta:
        app_label = "events"
        db_table = "meetings"
        ordering = ["-event__start_timestamp"]
        indexes = [
            models.Index(fields=["status", "reminder_sent"]),
        ]

    def __str__(self):
        date_str = self.event.start_timestamp.strftime("%Y-%m-%d %H:%M") if self.event.start_timestamp else "(no date)"
        return f"Meeting — {date_str}"


class CalendarFeedToken(models.Model):
    """Token-based auth for iCal calendar feeds. No login required — token IS the auth."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="calendar_feed_token")
    token = models.CharField(max_length=64, unique=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_accessed_at = models.DateTimeField(null=True, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        app_label = "events"
        db_table = "calendar_feed_tokens"

    def __str__(self):
        return f"Calendar feed for {self.user}"
