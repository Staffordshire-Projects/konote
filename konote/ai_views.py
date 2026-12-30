"""AI endpoints (HTMX) that send text about participants to the agency's AI service.

Both need the participant-data switch, which is off until an administrator
turns it on, and a service in INSIGHTS_API_BASE. See konote/ai.py.
"""
import json
import logging
from uuid import uuid4

from django.contrib.auth.decorators import login_required
from django.http import HttpResponseForbidden
from django.shortcuts import render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST
from django_ratelimit.decorators import ratelimit

from apps.admin_settings.models import FeatureToggle
from apps.auth_app.constants import ROLE_EXECUTIVE
from apps.auth_app.decorators import requires_permission
from apps.reports.pii_scrub import scrub_pii
from konote import ai
from konote.encryption import DecryptionError, decrypt_field, encrypt_field
from konote.forms import OutcomeInsightsForm, TargetSuggestForm
from konote.utils import get_client_ip

logger = logging.getLogger(__name__)

AI_RATE_LIMIT_RETRY_AFTER = 300


def ai_rate_limited_response(request, template_name="ai/_error.html"):
    """Return a standardized HTMX-friendly 429 response for AI endpoints."""
    message = _("Too many requests. Please wait a few minutes before trying again.")
    response = render(request, template_name, {"message": message, "error": message})
    response.status_code = 429
    response["Retry-After"] = str(AI_RATE_LIMIT_RETRY_AFTER)
    return response


# ── Switches ────────────────────────────────────────────────────────


def _ai_tools_enabled():
    """True if the general AI switch is on and OpenRouter has a key."""
    return ai.is_ai_available() and FeatureToggle.get_all_flags().get("ai_assist_tools_only", True)


def _ai_participant_data_enabled():
    """True if text about participants may be sent to the agency's AI service.

    Needs both switches and a usable INSIGHTS_API_BASE. The participant-data
    switch is off by default; an agency must choose it.
    """
    flags = FeatureToggle.get_all_flags()
    return (
        flags.get("ai_assist_tools_only", True)
        and flags.get("ai_assist_participant_data", False)
        and ai.is_participant_ai_configured()
    )


# ── Names to remove ─────────────────────────────────────────────────


def _name_parts(names):
    """Return each name, and each word in it of three letters or more.

    Shorter words are left alone: "de" or "la" would remove ordinary French.
    """
    parts = set()
    for name in names:
        name = (name or "").strip()
        if len(name) >= 2:
            parts.add(name)
            parts.update(word for word in name.split() if len(word) >= 3)
    return parts


def _client_names(client):
    return [client.first_name, client.middle_name, client.last_name, client.preferred_name]


def _get_active_staff_names():
    """Collect names of all active staff for PII scrubbing."""
    from apps.auth_app.models import User

    return _name_parts(
        User.objects.filter(is_active=True).values_list("display_name", flat=True)
    )


def get_program_known_names(program):
    """Collect the names of staff and of everyone ever enrolled in a program."""
    from apps.clients.models import ClientFile, ClientProgramEnrolment

    client_ids = ClientProgramEnrolment.objects.filter(program=program).values("client_file_id")
    known_names = _get_active_staff_names()
    for client in ClientFile.objects.filter(pk__in=client_ids):
        known_names |= _name_parts(_client_names(client))
    return known_names


# ── Record of use ───────────────────────────────────────────────────


def log_ai_use(request, feature, program=None, client_id=None, items=1):
    """Record that participant text was sent out: who, when, where, how much.

    Never the text itself, because the audit log is not encrypted.
    """
    from apps.audit.models import AuditLog

    AuditLog.objects.using("audit").create(
        event_timestamp=timezone.now(),
        user_id=request.user.pk,
        user_display=str(request.user),
        ip_address=get_client_ip(request),
        action="export",
        resource_type="ai_request",
        resource_id=client_id or 0,
        program_id=program.pk if program else None,
        metadata={
            "feature": feature,
            "sent_to": ai.participant_provider()["host"],
            "items": items,
        },
        is_demo_context=getattr(request.user, "is_demo", False),
    )


# ── Goal drafts ─────────────────────────────────────────────────────


def _suggestion_prefix(client_id):
    return f"goal_suggestion_{client_id}_"


def store_goal_suggestion(request, client_id, suggestion):
    """Keep a goal draft in the session, encrypted, and return its key.

    Sessions are stored in the database as readable text. Only the newest
    draft for each participant is kept.
    """
    prefix = _suggestion_prefix(client_id)
    for old_key in [k for k in request.session.keys() if k.startswith(prefix)]:
        del request.session[old_key]
    key = f"{prefix}{uuid4().hex[:8]}"
    request.session[key] = encrypt_field(json.dumps(suggestion)).decode("ascii")
    return key


def pop_goal_suggestion(request, client_id, key):
    """Return this participant's stored goal draft once, or None."""
    if not key.startswith(_suggestion_prefix(client_id)):
        return None
    stored = request.session.pop(key, None)
    if not stored:
        return None
    try:
        return json.loads(decrypt_field(stored.encode("ascii")))
    except (AttributeError, DecryptionError, UnicodeEncodeError, ValueError):
        return None


@login_required
@require_POST
@ratelimit(key="user", rate="20/h", method="POST", block=False)
def suggest_target_view(request):
    """Draft a goal from the participant's own words. HTMX POST."""
    if getattr(request, "limited", False):
        return ai_rate_limited_response(request, template_name="plans/_ai_suggest_error.html")

    if not _ai_participant_data_enabled():
        return HttpResponseForbidden(_("AI features are not enabled."))

    form = TargetSuggestForm(request.POST)
    if not form.is_valid():
        return render(request, "ai/_error.html", {
            "message": _("Please describe what the participant wants to work on."),
        })

    from django.db.models import Q

    from apps.plans.models import MetricDefinition, PlanSection
    from apps.plans.views import _can_edit_plan
    from apps.programs.access import (
        get_client_or_403, get_user_program_ids, get_working_program, in_programs,
    )

    participant_words = form.cleaned_data["participant_words"]
    client = get_client_or_403(request, form.cleaned_data["client_id"])
    if client is None:
        return HttpResponseForbidden(_("You do not have access to this client."))
    if not _can_edit_plan(request.user, client):
        return HttpResponseForbidden(_("You don't have permission to edit this plan."))

    program = get_working_program(request, client, "plan.edit")
    known_names = get_program_known_names(program) | _name_parts(_client_names(client))

    # Only sections of the user's own programs, as on the plan page
    program_ids = get_user_program_ids(
        request.user, getattr(request, "active_program_ids", None),
    )
    sections = list(
        PlanSection.objects.filter(
            in_programs(program_ids, "program"), client_file=client, status="default",
        ).values("pk", "name")
    )

    # Metrics can be written for one person's goal, so their text is scrubbed too
    metric_catalogue = [
        {
            "metric_id": m["id"],
            "name": scrub_pii(m["name"], known_names),
            "definition": scrub_pii(m["definition"], known_names),
            "category": m["category"],
        }
        for m in MetricDefinition.objects.filter(
            Q(owning_program__isnull=True) | Q(owning_program=program),
            is_enabled=True, status="active",
        ).values("id", "name", "definition", "category")
    ]
    section_names = {scrub_pii(s["name"], known_names): s for s in sections}

    log_ai_use(request, "goal_draft", program=program, client_id=client.pk)
    result = ai.suggest_target(
        scrub_pii(participant_words, known_names),
        program.name,
        metric_catalogue,
        list(section_names),
    )
    if result is None:
        return render(request, "plans/_ai_suggest_error.html")

    # Their own words, as typed, not the filtered copy the service returned
    result["client_goal"] = participant_words

    # The service saw filtered names: put back the real section and metric names
    suggested = result["suggested_section"].lower().strip()
    matched = next(
        (s for name, s in section_names.items() if name.lower().strip() == suggested), None,
    )
    if matched:
        result["suggested_section"] = matched["name"]
    real_names = dict(
        MetricDefinition.objects.filter(
            pk__in=[m["metric_id"] for m in result["metrics"]],
        ).values_list("pk", "name")
    )
    for metric in result["metrics"]:
        metric["name"] = real_names.get(metric["metric_id"], metric["name"])

    return render(request, "plans/_ai_suggestion.html", {
        "suggestion": result,
        "suggestion_json": json.dumps(result),
        "suggestion_key": store_goal_suggestion(request, client.pk, result),
        "client": client,
        "matched_section_pk": matched["pk"] if matched else None,
        "custom_metric": result.get("custom_metric"),
    })


# ── Summary of participant feedback ─────────────────────────────────


@login_required
@require_POST
@requires_permission("insights.view")
@ratelimit(key="user", rate="10/h", method="POST", block=False)
def outcome_insights_view(request):
    """Draft a report summary from a program's trends and participant quotes.

    The draft is shown once and not stored, because it can hold quotes.
    """
    template = "reports/_insights_ai.html"
    if getattr(request, "limited", False):
        return ai_rate_limited_response(request, template_name=template)

    if not _ai_participant_data_enabled():
        return HttpResponseForbidden(_("AI participant data features are not enabled."))

    form = OutcomeInsightsForm(request.POST, user=request.user)
    if not form.is_valid():
        if "program_id" in form.errors and request.POST.get("program_id"):
            return HttpResponseForbidden(_("You do not have access to this program."))
        return render(request, template, {
            "error": _("Please select a program and date range first."),
        })

    from apps.notes.models import SuggestionTheme
    from apps.notes.theme_engine import process_ai_themes
    from apps.programs.access import get_blocked_client_ids
    from apps.programs.models import UserProgramRole
    from apps.reports.insights import collect_quotes, get_structured_insights

    program = form.cleaned_data["program_id"]
    date_from, date_to = form.cleaned_data["date_from"], form.cleaned_data["date_to"]

    structured = get_structured_insights(program=program, date_from=date_from, date_to=date_to)
    quotes = collect_quotes(
        program=program, date_from=date_from, date_to=date_to,
        max_quotes=30, include_dates=False,
        exclude_client_ids=get_blocked_client_ids(request.user),
    )
    # Same rule as the Insights page: executives see suggestions, not other quotes
    roles = set(
        UserProgramRole.objects.filter(user=request.user, status="active")
        .values_list("role", flat=True)
    )
    if roles <= {ROLE_EXECUTIVE}:
        quotes = [q for q in quotes if q.get("source") == "suggestion"]

    if not quotes and structured["note_count"] < 20:
        return render(request, template, {
            "error": _("Not enough data to generate a meaningful summary."),
        })

    # Only the filtered text, goal name, language and suggestion mark are sent.
    # The note of each quote stays here, to link themes back to it afterwards.
    known_names = get_program_known_names(program)
    scrubbed_quotes, quote_source_map = [], {}
    for quote in quotes:
        text = scrub_pii(quote["text"], known_names)
        scrubbed = {
            "text": text,
            "target_name": scrub_pii(quote.get("target_name", ""), known_names),
            "lang": quote.get("lang", "en"),
        }
        if quote.get("source") == "suggestion":
            scrubbed["source"] = "suggestion"
            scrubbed["priority"] = quote.get("priority", "")
        scrubbed_quotes.append(scrubbed)
        quote_source_map[text] = quote["note_id"]

    theme_names = [
        scrub_pii(name, known_names)
        for name in SuggestionTheme.objects.active()
        .filter(program=program).values_list("name", flat=True)
    ]

    log_ai_use(request, "feedback_summary", program=program, items=len(scrubbed_quotes))
    result = ai.generate_outcome_insights(
        program.name, f"{date_from} to {date_to}", structured, scrubbed_quotes,
        existing_theme_names=theme_names,
    )
    if result is None:
        return render(request, template, {
            "error": _("The AI summary could not be made or checked. The data on this page is not affected."),
        })

    if result.get("suggestion_themes"):
        try:
            process_ai_themes(result["suggestion_themes"], quote_source_map, program)
        except Exception:
            logger.exception("Failed to process AI suggestion themes")

    return render(request, template, {
        "summary": result,
        "program_id": program.pk,
        "date_from": date_from.isoformat(),
        "date_to": date_to.isoformat(),
        "generated_at": timezone.now(),
    })
