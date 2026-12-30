"""Admin settings views: dashboard, terminology, features, instance settings."""
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.http import Http404
from django.shortcuts import redirect, render
from django.utils import timezone as tz
from django.utils.translation import gettext as _, gettext_lazy as _lazy

from apps.auth_app.decorators import admin_required, demo_read_only

from .forms import (
    DemoDataForm, FeatureToggleForm, InstanceSettingsForm,
    MessagingSettingsForm, OrganizationProfileForm, TerminologyForm,
)
from .models import (
    DEFAULT_TERMS, TERM_HELP_TEXT,
    FeatureToggle, InstanceSetting, OrganizationProfile, TerminologyOverride,
)


# --- Dashboard ---

@login_required
@admin_required
def dashboard(request):
    from apps.auth_app.models import Invite, User
    from apps.clients.models import ErasureRequest
    from apps.notes.models import ProgressNoteTemplate
    from apps.plans.models import MetricDefinition, PlanTemplate

    # State indicators for dashboard cards
    current_flags = FeatureToggle.get_all_flags()
    total_features = len(DEFAULT_FEATURES)
    enabled_features = sum(
        1 for key in DEFAULT_FEATURES
        if current_flags.get(key, key in FEATURES_DEFAULT_ENABLED)
    )
    terminology_overrides = TerminologyOverride.objects.count()
    active_users = User.objects.filter(is_active=True).count()
    active_invites = Invite.objects.filter(used_by__isnull=True, expires_at__gt=tz.now()).count()
    note_template_count = ProgressNoteTemplate.objects.count()

    # IMPROVE-1b: Instance Settings summary
    instance_settings_count = InstanceSetting.objects.count()

    # IMPROVE-1b: Demo Accounts summary
    demo_users = User.objects.filter(is_demo=True, is_active=True).count()
    pending_erasure_requests = ErasureRequest.objects.filter(status="pending").count()

    # Partners and report templates count
    from apps.reports.models import Partner, ReportTemplate
    partner_count = Partner.objects.count()
    report_template_count = ReportTemplate.objects.count()

    # Messaging capabilities for dashboard card
    current_settings = InstanceSetting.get_all()
    staff_messaging_enabled = current_settings.get("staff_messaging_enabled", "false") == "true"
    automated_reminders_enabled = current_settings.get("automated_reminders_enabled", "false") == "true"

    # Field access card (Tier 2+ only)
    from apps.admin_settings.models import get_access_tier
    from apps.clients.models import CustomFieldDefinition, FieldAccessConfig
    access_tier = get_access_tier()
    field_access_count = 0
    if access_tier >= 2:
        # Count core fields with view or edit access
        access_map = FieldAccessConfig.get_all_access()
        field_access_count += sum(1 for v in access_map.values() if v in ("view", "edit"))
        # Count custom fields with view or edit access
        field_access_count += CustomFieldDefinition.objects.filter(
            status="active", front_desk_access__in=["view", "edit"]
        ).count()

    # Access grants card (Tier 3 only)
    active_grant_count = 0
    active_reason_count = 0
    if access_tier >= 3:
        from apps.auth_app.models import AccessGrant, AccessGrantReason
        active_grant_count = AccessGrant.objects.filter(
            is_active=True, expires_at__gt=tz.now()
        ).count()
        active_reason_count = AccessGrantReason.objects.filter(is_active=True).count()

    # Metrics card — single query with conditional aggregation
    from django.db.models import Count, Q
    metric_counts = MetricDefinition.objects.filter(status="active").aggregate(
        total=Count("id"),
        enabled=Count("id", filter=Q(is_enabled=True)),
        custom=Count("id", filter=Q(is_library=False)),
    )
    total_metrics = metric_counts["total"]
    enabled_metrics = metric_counts["enabled"]
    custom_metrics = metric_counts["custom"]

    # Plan templates card
    plan_template_count = PlanTemplate.objects.count()

    # Organisation profile card
    org_profile = OrganizationProfile.objects.first()
    org_name = (org_profile.operating_name or org_profile.legal_name) if org_profile else ""

    from .start_views import start_available

    return render(request, "admin_settings/dashboard.html", {
        "start_available": start_available(),
        "enabled_features": enabled_features,
        "total_features": total_features,
        "terminology_overrides": terminology_overrides,
        "active_users": active_users,
        "active_invites": active_invites,
        "note_template_count": note_template_count,
        "instance_settings_count": instance_settings_count,
        "demo_users": demo_users,
        "pending_erasure_requests": pending_erasure_requests,
        "partner_count": partner_count,
        "report_template_count": report_template_count,
        "staff_messaging_enabled": staff_messaging_enabled,
        "automated_reminders_enabled": automated_reminders_enabled,
        "access_tier": access_tier,
        "field_access_count": field_access_count,
        "active_grant_count": active_grant_count,
        "active_reason_count": active_reason_count,
        "total_metrics": total_metrics,
        "enabled_metrics": enabled_metrics,
        "custom_metrics": custom_metrics,
        "plan_template_count": plan_template_count,
        "org_name": org_name,
        "demo_mode": settings.DEMO_MODE,
    })


# --- Terminology ---

@login_required
@admin_required
@demo_read_only
def terminology(request):
    # Build lookup of current overrides from database
    overrides = {
        obj.term_key: obj
        for obj in TerminologyOverride.objects.all()
    }

    if request.method == "POST":
        # Build current terms dicts for form initialisation
        current_terms_en = {}
        current_terms_fr = {}
        for key, defaults in DEFAULT_TERMS.items():
            default_en, _default_fr = defaults
            if key in overrides:
                current_terms_en[key] = overrides[key].display_value
                current_terms_fr[key] = overrides[key].display_value_fr
            else:
                current_terms_en[key] = default_en

        form = TerminologyForm(
            request.POST,
            current_terms_en=current_terms_en,
            current_terms_fr=current_terms_fr,
        )
        if form.is_valid():
            form.save()
            messages.success(request, _("Terminology updated."))
            return redirect("admin_settings:terminology")

    # Build table data: key, defaults, current values, is_overridden
    term_rows = []
    for key, defaults in DEFAULT_TERMS.items():
        default_en, default_fr = defaults
        override = overrides.get(key)
        term_rows.append({
            "key": key,
            "default_en": default_en,
            "default_fr": default_fr,
            "current_en": override.display_value if override else default_en,
            "current_fr": override.display_value_fr if override else "",
            "is_overridden": key in overrides,
            "help_text": TERM_HELP_TEXT.get(key, ""),
        })

    return render(request, "admin_settings/terminology.html", {
        "term_rows": term_rows,
    })


@login_required
@admin_required
@demo_read_only
def terminology_reset(request, term_key):
    """Delete an override, reverting to default."""
    if request.method == "POST":
        TerminologyOverride.objects.filter(term_key=term_key).delete()
        messages.success(request, _("Reset '%(term_key)s' to default.") % {"term_key": term_key})
    return redirect("admin_settings:terminology")


# --- Feature Toggles ---

DEFAULT_FEATURES = {
    "programs": {
        "label": _lazy("Programs"),
        "description": _lazy("Organise services into separate programs with their own staff, templates, and metrics."),
        "when_on": [_lazy("Staff see a program selector when viewing participants"), _lazy("Participants can be enrolled in multiple programs"), _lazy("Templates and metrics can be scoped per program")],
        "when_off": [_lazy("All participants appear in a single list"), _lazy("Program enrolments are hidden but data is preserved")],
        "depends_on": [],
        "used_by": ["program_reports", "cross_program_note_sharing"],
    },
    "custom_fields": {
        "label": _lazy("Custom Participant Fields"),
        "description": _lazy("Add extra data fields to participant files (funding source, referral date, etc.)."),
        "when_on": [_lazy("Staff see custom field groups on participant files"), _lazy("Custom fields appear in registration forms")],
        "when_off": [_lazy("Custom field sections are hidden"), _lazy("Existing field data is preserved")],
        "depends_on": [],
        "used_by": [],
    },
    "alerts": {
        "label": _lazy("Safety Alerts"),
        "description": _lazy("Staff can post a safety alert on a participant file. KoNote does not create alerts from scores."),
        "when_on": [_lazy("Alerts entered by staff appear on participant files"), _lazy("Staff see alert counts on the dashboard")],
        "when_off": [_lazy("Alerts are hidden from menus"), _lazy("Existing alerts are preserved")],
        "depends_on": [],
        "used_by": [],
    },
    "events": {
        "label": _lazy("Event Tracking"),
        "description": _lazy("Record significant events like intake, discharge, crisis, and milestones on participant timelines."),
        "when_on": [_lazy("Staff can record events on participant files"), _lazy("Events appear on the participant timeline")],
        "when_off": [_lazy("Event recording is hidden"), _lazy("Existing events are preserved on timelines")],
        "depends_on": [],
        "used_by": [],
    },
    "program_reports": {
        "label": _lazy("Program Reports"),
        "description": _lazy("Generate formatted outcome reports for funders with demographic breakdowns."),
        "when_on": [_lazy("Executives and PMs can generate and export program reports"), _lazy("Report template management is available")],
        "when_off": [_lazy("Report generation menu is hidden"), _lazy("Existing reports remain downloadable")],
        "depends_on": [],
        "used_by": [],
    },
    "require_client_consent": {
        "label": _lazy("Consent Requirement"),
        "description": _lazy("Require documented participant consent before creating progress notes (PIPEDA/PHIPA compliance)."),
        "when_on": [_lazy("Staff see a consent checkbox on every progress note"), _lazy("Notes cannot be saved without confirming consent")],
        "when_off": [_lazy("Consent checkbox is hidden"), _lazy("Notes can be saved without consent confirmation")],
        "depends_on": [],
        "used_by": [],
    },
    "messaging_email": {
        "label": _lazy("Email Messaging"),
        "description": _lazy("Send email reminders to participants who have consented."),
        "when_on": [_lazy("Staff can send email reminders from the meetings page"), _lazy("Automated email reminders can be scheduled")],
        "when_off": [_lazy("Email sending is disabled"), _lazy("Communication logs are still available for record-keeping")],
        "depends_on": [],
        "used_by": [],
        "requires_config": ["EMAIL_HOST", "EMAIL_HOST_USER", "EMAIL_HOST_PASSWORD"],
    },
    "messaging_sms": {
        "label": _lazy("SMS Messaging"),
        "description": _lazy("Send text message reminders to participants who have consented (requires Twilio)."),
        "when_on": [_lazy("Staff can send SMS reminders from the meetings page"), _lazy("Automated SMS reminders can be scheduled")],
        "when_off": [_lazy("SMS sending is disabled"), _lazy("Communication logs are still available for record-keeping")],
        "depends_on": [],
        "used_by": [],
        "requires_config": ["TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_FROM_NUMBER"],
    },
    "participant_portal": {
        "label": _lazy("Participant Portal"),
        "description": _lazy("Secure portal where participants view their goals and progress."),
        "when_on": [_lazy("Staff can invite participants to the portal"), _lazy("Participants can see their goals, progress and milestones, and ask for a correction")],
        "when_off": [_lazy("Portal invitation and access is disabled"), _lazy("Existing portal accounts are deactivated")],
        "depends_on": [],
        "used_by": [],
    },
    "surveys": {
        "label": _lazy("Surveys"),
        "description": _lazy("Structured feedback forms, filled in by staff, in the portal or through a link."),
        "when_on": [_lazy("Surveys menu appears in the navigation bar"), _lazy("Staff can assign and enter surveys on participant files"), _lazy("Surveys appear in the participant portal")],
        "when_off": [_lazy("Surveys menu and tab are hidden"), _lazy("Existing survey data is preserved")],
        "depends_on": [],
        "used_by": [],
    },
    "ai_assist_tools_only": {
        "label": _lazy("AI Tools"),
        "description": _lazy("AI writes a short note on why a metric is worth tracking, and suggests standard codes for metrics and programs. It is sent their names and descriptions, not participant text."),
        "when_on": [
            _lazy("New metrics get a rationale written by AI, if an OpenRouter key is set"),
            _lazy("AI suggests standard codes for metrics and programs"),
            _lazy("AI on participant text can be turned on separately"),
        ],
        "when_off": [
            _lazy("All AI features are off, including AI on participant text"),
            _lazy("New metrics get a standard note instead"),
        ],
        "depends_on": [],
        "used_by": ["ai_assist_participant_data"],
    },
    "ai_assist_participant_data": {
        "label": _lazy("AI on Participant Text"),
        "description": _lazy("AI drafts goals from a participant's own words, suggests standard codes for goals, summarises participant feedback and answers questions about suggestions. The text is sent to the AI service your agency chose. Known names and number patterns are removed first, but other identifying details can remain."),
        "when_on": [
            _lazy("Staff can ask for a goal draft based on what the participant said"),
            _lazy("AI suggests standard codes for goals"),
            _lazy("Outcome Insights can draft a summary of participant feedback"),
            _lazy("Managers can ask a question about participant suggestions"),
            _lazy("Participants' words are sent to your agency's AI service, and each use is in the audit log"),
        ],
        "when_off": [
            _lazy("Goals are written by staff, and feedback is grouped by keywords"),
            _lazy("No participant text is sent to AI services"),
        ],
        "depends_on": ["ai_assist_tools_only"],
        "used_by": [],
        "requires_config": ["INSIGHTS_API_BASE"],
    },
    "groups": {
        "label": _lazy("Groups"),
        "description": _lazy("Group sessions and attendance tracking."),
        "when_on": [_lazy("Groups menu appears in the navigation bar"), _lazy("Staff can create groups, record sessions, and track attendance")],
        "when_off": [_lazy("Groups menu is hidden"), _lazy("Existing group data is preserved")],
        "depends_on": [],
        "used_by": [],
    },
    "quick_notes": {
        "label": _lazy("Quick Notes"),
        "description": _lazy("Lightweight contact logging for phone calls, texts, emails, and brief interactions."),
        "when_on": [_lazy("Quick note buttons appear on participant files"), _lazy("Staff can log brief contacts without a full note form")],
        "when_off": [_lazy("Quick note buttons are hidden"), _lazy("Existing quick notes are preserved")],
        "depends_on": [],
        "used_by": [],
    },
    "analysis_charts": {
        "label": _lazy("Analysis Charts"),
        "description": _lazy("Progress visualisation charts on participant files showing metric trends over time."),
        "when_on": [_lazy("Analysis tab with charts appears on participant files")],
        "when_off": [_lazy("Analysis tab is hidden"), _lazy("Metric data is still recorded in notes")],
        "depends_on": [],
        "used_by": [],
    },
    "cross_program_note_sharing": {
        "label": _lazy("Cross-Program Note Sharing"),
        "description": _lazy("Show staff the notes of all the programs they work in. Notes never open to staff outside the program that wrote them."),
        "when_on": [_lazy("Staff who work in several programs see the notes of all their programs together")],
        "when_off": [_lazy("Staff who work in several programs see the notes of one program at a time")],
        "depends_on": ["programs"],
        "used_by": [],
    },
    "circles": {
        "label": _lazy("Circles"),
        "description": _lazy("Track families, households, and support networks as circles of connected people."),
        "when_on": [
            _lazy("Circles menu appears in the navigation bar"),
            _lazy("Staff can create circles and manage members"),
            _lazy("Circle membership shows on participant files"),
            _lazy("Notes can be tagged to a circle"),
            _lazy("DV safety: circles with blocked members and fewer than 4 visible members are automatically hidden"),
        ],
        "when_off": [_lazy("Circles menu is hidden — existing circle data is preserved")],
        "depends_on": [],
        "used_by": [],
    },
}

# Features that default to enabled (most default to disabled)
FEATURES_DEFAULT_ENABLED = {
    "require_client_consent", "cross_program_note_sharing", "ai_assist_tools_only",
}


def _build_ai_processing_summary(current_flags):
    """Say which AI service gets what, for the Features page."""
    from django.conf import settings as django_settings

    from konote import ai

    tools_enabled = current_flags.get("ai_assist_tools_only", True)
    participant_enabled = current_flags.get("ai_assist_participant_data", False)

    if ai.is_ai_available():
        tools_detail = _("Metric and program descriptions go to OpenRouter, model %(model)s.") % {
            "model": django_settings.OPENROUTER_MODEL,
        }
    else:
        tools_detail = _("No OpenRouter key is set, so nothing is sent.")

    provider = ai.participant_provider()
    service = {"host": provider["host"], "model": provider["model"]}
    if provider["problem"] == "missing":
        participant_detail = _("No service is set for participant text (INSIGHTS_API_BASE), so nothing is sent.")
    elif provider["problem"]:
        participant_detail = _("The address in INSIGHTS_API_BASE cannot be used: it needs https, and must be in INSIGHTS_ALLOWED_HOSTS if that is set. Nothing is sent.")
    elif not (tools_enabled and participant_enabled):
        participant_detail = _("Turned off, so nothing is sent. If you turn it on, participant text will go to %(host)s, model %(model)s.") % service
    elif provider["is_local"]:
        participant_detail = _("Participant text goes to an AI service on this server, model %(model)s.") % service
    else:
        participant_detail = _("Participant text goes to %(host)s, model %(model)s. Check which country it is in and what it keeps.") % service

    return {
        "tools_enabled": tools_enabled,
        "tools_detail": tools_detail,
        "participant_enabled": tools_enabled and participant_enabled,
        "participant_detail": participant_detail,
    }


def _log_participant_ai_switch(request, enabled):
    """Record who turned AI on participant text on or off."""
    from apps.audit.models import AuditLog

    AuditLog.objects.using("audit").create(
        event_timestamp=tz.now(),
        user_id=request.user.pk,
        user_display=getattr(request.user, "display_name", str(request.user)),
        action="update",
        resource_type="feature_toggle",
        resource_id=0,
        metadata={
            "feature_key": "ai_assist_participant_data",
            "new_state": "enabled" if enabled else "disabled",
        },
    )


@login_required
@admin_required
@demo_read_only
def features(request):
    if request.method == "POST":
        form = FeatureToggleForm(request.POST)
        if form.is_valid():
            feature_key = form.cleaned_data["feature_key"]
            action = form.cleaned_data["action"]
            FeatureToggle.objects.update_or_create(
                feature_key=feature_key,
                defaults={"is_enabled": action == "enable"},
            )
            if feature_key == "ai_assist_participant_data":
                _log_participant_ai_switch(request, action == "enable")
            if action == "enable":
                messages.success(request, _("Feature '%(feature)s' enabled.") % {"feature": feature_key})
            else:
                messages.success(request, _("Feature '%(feature)s' disabled.") % {"feature": feature_key})
            return redirect("admin_settings:features")

    # Build feature list with current state
    current_flags = FeatureToggle.get_all_flags()
    feature_rows = []
    for key, info in DEFAULT_FEATURES.items():
        # Some features default to enabled (e.g., consent requirement for PIPEDA)
        default_state = key in FEATURES_DEFAULT_ENABLED
        feature_rows.append({
            "key": key,
            "label": info["label"],
            "description": info["description"],
            "when_on": info["when_on"],
            "when_off": info["when_off"],
            "depends_on": info.get("depends_on", []),
            "used_by": info.get("used_by", []),
            "requires_config": info.get("requires_config", []),
            "is_enabled": current_flags.get(key, default_state),
        })

    ai_processing_summary = _build_ai_processing_summary(current_flags)

    return render(request, "admin_settings/features.html", {
        "feature_rows": feature_rows,
        "ai_processing_summary": ai_processing_summary,
    })


@login_required
@admin_required
def feature_toggle_confirm(request, feature_key):
    """Return an HTMX partial showing impact info and confirm/cancel buttons."""
    info = DEFAULT_FEATURES.get(feature_key)
    if not info:
        return render(request, "admin_settings/_feature_toggle_confirm.html", {
            "error": _("Unknown feature: %(key)s") % {"key": feature_key},
        })

    current_flags = FeatureToggle.get_all_flags()
    default_state = feature_key in FEATURES_DEFAULT_ENABLED
    is_enabled = current_flags.get(feature_key, default_state)
    action = "disable" if is_enabled else "enable"

    # Resolve dependency labels for display
    dep_labels = [
        str(DEFAULT_FEATURES[k]["label"])
        for k in info.get("depends_on", [])
        if k in DEFAULT_FEATURES
    ]
    used_by_labels = [
        str(DEFAULT_FEATURES[k]["label"])
        for k in info.get("used_by", [])
        if k in DEFAULT_FEATURES
    ]

    return render(request, "admin_settings/_feature_toggle_confirm.html", {
        "feature_key": feature_key,
        "label": info["label"],
        "action": action,
        "impact_items": info["when_off"] if is_enabled else info["when_on"],
        "depends_on": dep_labels,
        "used_by": used_by_labels,
        "requires_config": info.get("requires_config", []),
        "is_enabled": is_enabled,
    })


@login_required
@admin_required
@demo_read_only
def feature_toggle_action(request, feature_key):
    """Perform the toggle and return an HTMX success partial."""
    if request.method != "POST":
        return redirect("admin_settings:features")

    info = DEFAULT_FEATURES.get(feature_key)
    if not info:
        return redirect("admin_settings:features")

    current_flags = FeatureToggle.get_all_flags()
    default_state = feature_key in FEATURES_DEFAULT_ENABLED
    was_enabled = current_flags.get(feature_key, default_state)
    new_state = not was_enabled

    FeatureToggle.objects.update_or_create(
        feature_key=feature_key,
        defaults={"is_enabled": new_state},
    )
    cache.delete("feature_toggles")

    if feature_key == "ai_assist_participant_data":
        _log_participant_ai_switch(request, new_state)

    return render(request, "admin_settings/_feature_toggle_success.html", {
        "feature_key": feature_key,
        "label": info["label"],
        "is_enabled": new_state,
        "action_taken": _("enabled") if new_state else _("disabled"),
    })


# --- Instance Settings ---

@login_required
@admin_required
@demo_read_only
def instance_settings(request):
    current_settings = InstanceSetting.get_all()
    if request.method == "POST":
        form = InstanceSettingsForm(request.POST, current_settings=current_settings)
        if form.is_valid():
            old_tier, new_tier = form.saved_tier, form.cleaned_data["access_tier"]
            form.save()
            if new_tier != old_tier:
                from apps.audit.models import AuditLog
                from konote.utils import get_client_ip
                AuditLog.objects.using("audit").create(
                    event_timestamp=tz.now(),
                    user_id=request.user.pk,
                    user_display=request.user.display_name,
                    ip_address=get_client_ip(request),
                    action="update",
                    resource_type="settings",
                    metadata={"setting": "access_tier", "old": old_tier, "new": new_tier},
                )
            messages.success(request, _("Settings updated."))
            return redirect("admin_settings:instance_settings")
    else:
        form = InstanceSettingsForm(current_settings=current_settings)
    return render(request, "admin_settings/instance_settings.html", {"form": form})


# --- Messaging Settings ---

@login_required
@admin_required
@demo_read_only
def messaging_settings(request):
    """Messaging configuration: profile cards, Safety-First, templates, channel status."""
    from apps.communications.models import SystemHealthCheck

    current_settings = InstanceSetting.get_all()
    current_flags = FeatureToggle.get_all_flags()

    if request.method == "POST":
        form = MessagingSettingsForm(request.POST, current_settings=current_settings)
        if form.is_valid():
            form.save()

            from apps.audit.models import AuditLog
            from django.utils import timezone as tz
            AuditLog.objects.using("audit").create(
                event_timestamp=tz.now(),
                user_id=request.user.pk,
                user_display=getattr(request.user, "display_name", str(request.user)),
                action="update",
                resource_type="messaging_settings",
                resource_id=0,
                metadata={"changed_fields": list(form.changed_data)},
            )

            messages.success(request, _("Messaging settings updated."))
            return redirect("admin_settings:messaging_settings")
    else:
        form = MessagingSettingsForm(current_settings=current_settings)

    # Channel status for display
    email_configured = current_flags.get("messaging_email", False)
    sms_configured = current_flags.get("messaging_sms", False)

    # Health status
    health_checks = {h.channel: h for h in SystemHealthCheck.objects.all()}

    staff_messaging_enabled = current_settings.get("staff_messaging_enabled", "false") == "true"
    automated_reminders_enabled = current_settings.get("automated_reminders_enabled", "false") == "true"
    safety_first = current_settings.get("safety_first_mode", "false") == "true"

    return render(request, "admin_settings/messaging_settings.html", {
        "form": form,
        "email_configured": email_configured,
        "sms_configured": sms_configured,
        "health_checks": health_checks,
        "staff_messaging_enabled": staff_messaging_enabled,
        "automated_reminders_enabled": automated_reminders_enabled,
        "safety_first": safety_first,
    })


# --- Demo Account Directory ---

@login_required
@admin_required
def demo_directory(request):
    """List all demo users and demo clients. Exists only on a demo site."""
    if not settings.DEMO_MODE:
        raise Http404

    from apps.auth_app.models import User
    from apps.clients.models import ClientFile, ClientProgramEnrolment
    from apps.programs.models import UserProgramRole

    demo_users = User.objects.filter(is_demo=True).order_by("-is_admin", "display_name")
    demo_clients = ClientFile.objects.demo().order_by("record_id")

    # Attach roles to each demo user
    user_roles = {}
    for role in UserProgramRole.objects.filter(user__is_demo=True, status="active").select_related("program"):
        user_roles.setdefault(role.user_id, []).append(role)

    user_data = []
    for user in demo_users:
        roles = user_roles.get(user.pk, [])
        role_display = ", ".join(
            f"{r.get_role_display()} ({r.program.name})" for r in roles
        )
        if user.is_admin:
            role_display = _("Administrator") + (f", {role_display}" if role_display else "")
        user_data.append({
            "user": user,
            "roles": role_display or _("No roles assigned"),
        })

    # Attach program enrolments to each demo client
    enrolments = {}
    for enrol in ClientProgramEnrolment.objects.filter(
        client_file__is_demo=True, status="active"
    ).select_related("program"):
        enrolments.setdefault(enrol.client_file_id, []).append(enrol.program.name)

    client_data = []
    for client in demo_clients:
        client_data.append({
            "client": client,
            "programs": ", ".join(enrolments.get(client.pk, [])) or _("Not enrolled"),
        })

    return render(request, "admin_settings/demo_directory.html", {
        "user_data": user_data,
        "client_data": client_data,
        "demo_user_count": len(user_data),
        "demo_client_count": len(client_data),
    })


# --- Demo Data Management ---

@login_required
@admin_required
def demo_data_management(request):
    """Manage demo data generation. Exists only on a demo site."""
    if not settings.DEMO_MODE:
        raise Http404

    from apps.auth_app.models import User
    from apps.clients.models import ClientFile
    from apps.notes.models import ProgressNote
    from apps.programs.models import Program

    demo_client_count = ClientFile.objects.filter(is_demo=True).count()
    demo_user_count = User.objects.filter(is_demo=True).count()
    demo_note_count = ProgressNote.objects.filter(
        client_file__is_demo=True
    ).count()
    active_program_count = Program.objects.filter(status="active").count()

    # Check when demo data was last generated
    last_generated = InstanceSetting.objects.filter(
        setting_key="demo_data_generated_at"
    ).values_list("setting_value", flat=True).first()

    if request.method == "POST":
        action = request.POST.get("action")

        if action == "generate":
            from apps.admin_settings.demo_engine import DemoDataEngine
            from io import StringIO

            demo_form = DemoDataForm(request.POST)
            if not demo_form.is_valid():
                messages.error(request, _("Invalid parameters for demo data generation."))
                return redirect("admin_settings:demo_data_management")

            clients_per_program = demo_form.cleaned_data["clients_per_program"]
            days_span = demo_form.cleaned_data["days_span"]

            output = StringIO()
            engine = DemoDataEngine(stdout=output, stderr=output)

            try:
                success = engine.run(
                    clients_per_program=clients_per_program,
                    days_span=days_span,
                    force=True,
                )
                if success:
                    # Store generation timestamp
                    from django.utils import timezone as tz
                    InstanceSetting.objects.update_or_create(
                        setting_key="demo_data_generated_at",
                        defaults={"setting_value": tz.now().isoformat()},
                    )
                    messages.success(request, _("Demo data generated successfully."))
                else:
                    messages.warning(request, _("Demo data generation did not complete. Check that programs are configured."))
            except Exception as e:
                messages.error(request, _("Error generating demo data: %(error)s") % {"error": str(e)})

            return redirect("admin_settings:demo_data_management")

        elif action == "clear":
            from apps.admin_settings.demo_engine import DemoDataEngine
            from io import StringIO

            output = StringIO()
            engine = DemoDataEngine(stdout=output, stderr=output)
            engine.cleanup_demo_data()

            InstanceSetting.objects.filter(
                setting_key="demo_data_generated_at"
            ).delete()

            messages.success(request, _("Demo data cleared successfully."))
            return redirect("admin_settings:demo_data_management")

    return render(request, "admin_settings/demo_data.html", {
        "demo_client_count": demo_client_count,
        "demo_user_count": demo_user_count,
        "demo_note_count": demo_note_count,
        "active_program_count": active_program_count,
        "last_generated": last_generated,
    })


# --- Organisation Profile ---

@login_required
@admin_required
@demo_read_only
def organization_profile(request):
    """Edit the singleton organisation profile."""
    profile = OrganizationProfile.get_solo()

    if request.method == "POST":
        form = OrganizationProfileForm(request.POST, instance=profile)
        if form.is_valid():
            form.save()
            messages.success(request, _("Organisation profile updated."))
            return redirect("admin_settings:organization_profile")
    else:
        form = OrganizationProfileForm(instance=profile)

    return render(request, "admin_settings/organization_profile.html", {
        "form": form,
        "profile": profile,
    })


# --- Configuration Overview ---

@login_required
@admin_required
def configuration_overview(request):
    """Read-only overview of all active configuration settings."""
    from django.db.models import Count, Q

    from apps.audit.models import AuditLog
    from apps.plans.models import MetricDefinition

    from .models import (
        ACCESS_TIER_CHOICES,
        FeatureToggle, InstanceSetting, OrganizationProfile, TerminologyOverride,
        get_access_tier,
    )

    # --- Organisation ---
    org = OrganizationProfile.get_solo()

    # --- Access & Privacy ---
    settings_all = InstanceSetting.get_all()
    access_tier = get_access_tier()
    access_tier_label = dict(ACCESS_TIER_CHOICES).get(str(access_tier), str(access_tier))

    privacy_officer_name = settings_all.get("privacy_officer_name", "")
    privacy_officer_email = settings_all.get("privacy_officer_email", "")

    # Feature-flag-based privacy settings
    current_flags = FeatureToggle.get_all_flags()
    consent_required = current_flags.get(
        "require_client_consent",
        "require_client_consent" in FEATURES_DEFAULT_ENABLED,
    )
    note_sharing_enabled = current_flags.get(
        "cross_program_note_sharing",
        "cross_program_note_sharing" in FEATURES_DEFAULT_ENABLED,
    )

    # --- Features ---
    feature_rows = []
    for key, info in DEFAULT_FEATURES.items():
        is_enabled = current_flags.get(key, key in FEATURES_DEFAULT_ENABLED)
        missing_config = []
        if "requires_config" in info:
            import os
            for env_var in info["requires_config"]:
                if not os.environ.get(env_var):
                    missing_config.append(env_var)
        feature_rows.append({
            "key": key,
            "label": info["label"],
            "description": info["description"],
            "is_enabled": is_enabled,
            "missing_config": missing_config,
        })

    # --- Terminology ---
    overrides = TerminologyOverride.objects.all()
    terminology_rows = []
    for obj in overrides:
        default_en, default_fr = DEFAULT_TERMS.get(obj.term_key, ("", ""))
        terminology_rows.append({
            "key": obj.term_key,
            "default_en": default_en,
            "current_en": obj.display_value,
            "current_fr": obj.display_value_fr,
            "updated_at": obj.updated_at,
        })

    # --- Metrics & Assessments ---
    metric_counts = MetricDefinition.objects.filter(status="active").aggregate(
        total=Count("id"),
        enabled=Count("id", filter=Q(is_enabled=True)),
    )
    enabled_metrics = metric_counts["enabled"]
    total_metrics = metric_counts["total"]

    # Standardized instruments (library metrics that are enabled)
    standardized_instruments = list(
        MetricDefinition.objects.filter(
            status="active", is_enabled=True, is_library=True,
        ).order_by("category", "name")
    )

    # --- Branding ---
    brand_colour = settings_all.get("brand_colour", "")
    session_timeout = settings_all.get("session_timeout_minutes", "30")

    # --- Integrations ---
    document_storage = settings_all.get("document_storage_provider", "")
    email_configured = bool(settings_all.get("email_host", ""))
    sms_configured = bool(settings_all.get("twilio_account_sid", ""))

    import os
    email_env = bool(os.environ.get("EMAIL_HOST"))
    sms_env = bool(os.environ.get("TWILIO_ACCOUNT_SID"))

    staff_messaging = settings_all.get("staff_messaging_enabled", "false") == "true"
    automated_reminders = settings_all.get("automated_reminders_enabled", "false") == "true"

    # --- Audit log (last 20 config-related entries) ---
    try:
        audit_entries = list(
            AuditLog.objects.using("audit").filter(
                resource_type__in=["settings", "Setting", "Toggle", "Terminology", "Profile"],
            ).order_by("-event_timestamp")[:20]
        )
        # Also try broader filter for object_type variations
        if not audit_entries:
            audit_entries = list(
                AuditLog.objects.using("audit").filter(
                    resource_type__icontains="setting",
                ).order_by("-event_timestamp")[:20]
            )
    except Exception:
        audit_entries = []

    return render(request, "admin_settings/configuration_overview.html", {
        # Organisation
        "org": org,
        # Access & Privacy
        "access_tier": access_tier,
        "access_tier_label": access_tier_label,
        "privacy_officer_name": privacy_officer_name,
        "privacy_officer_email": privacy_officer_email,
        "consent_required": consent_required,
        "note_sharing_enabled": note_sharing_enabled,
        # Features
        "feature_rows": feature_rows,
        # Terminology
        "terminology_rows": terminology_rows,
        # Metrics
        "enabled_metrics": enabled_metrics,
        "total_metrics": total_metrics,
        "standardized_instruments": standardized_instruments,
        # Branding
        "brand_colour": brand_colour,
        "session_timeout": session_timeout,
        # Integrations
        "document_storage": document_storage,
        "email_configured": email_configured or email_env,
        "sms_configured": sms_configured or sms_env,
        "staff_messaging": staff_messaging,
        "automated_reminders": automated_reminders,
        # Audit
        "audit_entries": audit_entries,
    })
