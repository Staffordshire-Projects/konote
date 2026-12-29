"""On-screen report preview views (REP-PREVIEW1).

Allows users to preview report data in the browser before downloading
as PDF/CSV.  Both the template-driven and ad-hoc export paths support
preview.

Security: applies the same permission decorators and aggregate-only
enforcement as the download views.  Executives still see aggregate data
only.  The ``is_aggregate_only_user()`` check is applied identically.

See tasks/design-rationale/reporting-architecture.md for architecture.
"""

import logging

from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.audit.models import AuditLog
from apps.auth_app.decorators import requires_permission

from .build_report import collect
from .export_engine import collect_report
from .forms import MetricExportForm, TemplateExportForm
from .utils import is_aggregate_only_user

logger = logging.getLogger(__name__)

from konote.utils import get_client_ip as _get_client_ip


def _querydict_to_pairs(qd):
    """Convert a QueryDict to a list of (key, value) tuples.

    Handles multi-value fields (like ``metrics``) by emitting one pair
    per value.  Excludes ``csrfmiddlewaretoken`` and ``preview`` since
    the download forms provide those themselves.
    """
    pairs = []
    for key in qd:
        if key in ("csrfmiddlewaretoken", "preview", "format"):
            continue
        values = qd.getlist(key)
        for val in values:
            if val and val.strip():
                pairs.append((key, val))
    return pairs


# ---------------------------------------------------------------------------
# Template-driven report preview
# ---------------------------------------------------------------------------

@login_required
@requires_permission("report.funder_report", allow_admin=True)
def template_report_preview(request):
    """Preview a template-driven report on screen.

    Accepts the same POST data as ``generate_report_form``.  Instead of
    generating a downloadable file, renders the report data in an HTML
    template so users can review before downloading.

    GET requests redirect to the generation form.
    """
    if request.method != "POST":
        return redirect("reports:generate_report")

    form = TemplateExportForm(request.POST, user=request.user)
    if not form.is_valid():
        has_templates = form.fields["report_template"].queryset.exists()
        return render(request, "reports/export_template_driven.html", {
            "form": form,
            "has_templates": has_templates,
        })

    template = form.cleaned_data["report_template"]
    date_from = form.cleaned_data["date_from"]
    date_to = form.cleaned_data["date_to"]
    period_label = form.cleaned_data.get("period_label", f"{date_from} to {date_to}")

    from django.contrib import messages
    if not template.partner.get_programs().exists():
        messages.error(request, _("No programs are linked to this report template."))
        return render(request, "reports/export_template_driven.html", {
            "form": form,
            "has_templates": True,
        })
    try:
        report, _count = collect_report(
            template, date_from, date_to, period_label, request.user)
    except Exception:
        logger.exception("Failed to generate template report preview data")
        messages.error(
            request,
            _("Something went wrong generating the preview. Please try again."),
        )
        return render(request, "reports/export_template_driven.html", {
            "form": form,
            "has_templates": True,
        })

    # Audit log for preview action
    AuditLog.objects.using("audit").create(
        event_timestamp=timezone.now(),
        user_id=request.user.pk,
        user_display=request.user.display_name,
        action="preview",
        resource_type="template_report",
        ip_address=_get_client_ip(request),
        is_demo_context=getattr(request.user, "is_demo", False),
        metadata={
            "template": template.name,
            "partner": template.partner.name,
            "period": period_label,
            "date_from": str(date_from),
            "date_to": str(date_to),
        },
    )

    return render(request, "reports/report_preview.html", {
        **report,
        "preview_type": "template",
        "download_url": reverse("reports:generate_report"),
        "form_pairs": _querydict_to_pairs(request.POST),
    })


# ---------------------------------------------------------------------------
# Ad-hoc export preview
# ---------------------------------------------------------------------------

@login_required
@requires_permission("report.program_report", allow_admin=True)
def adhoc_report_preview(request):
    """Preview an ad-hoc export on screen.

    Accepts the same POST data as ``export_form``.  Instead of
    generating a downloadable file, renders aggregate data in an HTML
    table so users can review before downloading.

    Aggregate-only enforcement is identical to the download path:
    executives see summary statistics only.

    GET requests redirect to the export form.
    """
    from .views import _program_scope

    if request.method != "POST":
        return redirect("reports:export_form")

    is_aggregate = is_aggregate_only_user(request.user)
    form = MetricExportForm(request.POST, user=request.user)
    if not form.is_valid():
        return render(request, "reports/export_form.html", {
            "form": form,
            "is_aggregate_only": is_aggregate,
        })

    programs, totals_only, refusal = _program_scope(form, request.user)
    if refusal:
        return refusal
    report = collect(form, programs, request.user, totals_only)
    if not report["exact_people"]:
        return render(request, "reports/export_form.html", {
            "form": form,
            "no_data": True,
            "is_aggregate_only": is_aggregate,
        })

    AuditLog.objects.using("audit").create(
        event_timestamp=timezone.now(),
        user_id=request.user.pk,
        user_display=request.user.display_name,
        action="preview",
        resource_type="metric_report",
        ip_address=_get_client_ip(request),
        is_demo_context=getattr(request.user, "is_demo", False),
        metadata={
            "program": str(report["program_name"]),
            "all_programs": form.is_all_programs,
            "metrics": [m.name for m in form.cleaned_data["metrics"]],
            "date_from": str(report["date_from"]),
            "date_to": str(report["date_to"]),
            "export_mode": "aggregate" if totals_only else "individual",
        },
    )
    return render(request, "reports/report_preview.html", {
        **report,
        "preview_type": "adhoc",
        "download_url": reverse("reports:export_form"),
        "form_pairs": _querydict_to_pairs(request.POST),
    })
