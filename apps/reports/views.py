"""Report views — aggregate metric CSV export, report template report, client analysis charts, and secure links."""
import datetime as dt
import json
import logging
import os
import uuid
from datetime import datetime, timedelta

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.mail import send_mail
from django.db.models import DateTimeField, F, Q
from django.db.models.functions import Coalesce
from django.http import FileResponse, HttpResponse, HttpResponseForbidden
from django.shortcuts import get_object_or_404, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.audit.models import AuditLog
from apps.auth_app.constants import ROLE_PROGRAM_MANAGER, ROLE_RANK, ROLE_STAFF
from apps.auth_app.decorators import admin_required, requires_permission
from apps.auth_app.models import User
from apps.notes.models import MetricValue
from apps.plans.models import PlanTarget, PlanTargetMetric
from apps.programs.access import in_programs
from apps.programs.models import UserProgramRole
from .build_report import collect, to_csv
from .csv_utils import sanitise_filename
from .models import ReportTemplate, SecureExportLink
from .forms import MetricExportForm, TemplateExportForm, build_period_choices
from .pdf_utils import html_to_pdf, is_pdf_available, render_html_string
from .utils import (
    can_create_export,
    can_download_pii_export,
    get_manageable_programs,
    is_aggregate_only_user,
)

logger = logging.getLogger(__name__)


from konote.utils import get_client_ip as _get_client_ip
from konote.viewed_clients import record_shown


def _notify_admins_elevated_export(link, request):
    """
    Send email notification to all active admins about an elevated export.

    Elevated exports (100+ clients or includes notes) have a delay before
    download is available. This notification gives admins time to review
    and revoke if needed.

    Fails gracefully — logs a warning if email sending fails but does not
    block the export creation.
    """
    # Use configured notification recipients, falling back to all active admins
    admin_emails = list(getattr(settings, "EXPORT_NOTIFICATION_EMAILS", []))
    if not admin_emails:
        admins = User.objects.filter(is_admin=True, is_active=True)
        admin_emails = [u.email for u in admins if u.email]
    if not admin_emails:
        logger.warning("No email addresses found for elevated export notification (link %s)", link.id)
        return

    manage_url = request.build_absolute_uri(
        reverse("reports:manage_export_links")
    )

    context = {
        "link": link,
        "creator_name": link.created_by.display_name,
        "creator_email": link.created_by.email or "no email on file",
        "manage_url": manage_url,
        "available_at": link.available_at,
        "delay_minutes": getattr(settings, "ELEVATED_EXPORT_DELAY_MINUTES", 10),
    }

    subject = f"Elevated Export Alert — {link.client_count} clients"
    text_body = render_to_string("reports/email/elevated_export_alert.txt", context)
    html_body = render_to_string("reports/email/elevated_export_alert.html", context)

    try:
        send_mail(
            subject=subject,
            message=text_body,
            html_message=html_body,
            from_email=None,  # Uses DEFAULT_FROM_EMAIL
            recipient_list=admin_emails,
        )
        SecureExportLink.objects.filter(pk=link.pk).update(
            admin_notified_at=timezone.now()
        )
    except Exception:
        logger.warning(
            "Failed to send elevated export notification for link %s",
            link.id,
            exc_info=True,
        )


def _save_export_and_create_link(request, content, filename, export_type,
                                  client_count, includes_notes, recipient,
                                  filters_dict=None, contains_pii=True):
    """
    Save export content to a temp file and create a SecureExportLink.

    Args:
        request: The HTTP request (for user info).
        content: File content — str for CSV, bytes for PDF.
        filename: Display filename for downloads (e.g., "export_2026-02-05.csv").
        export_type: One of "metrics", "standard_report".
        client_count: Number of clients in the export.
        includes_notes: Whether clinical note content is included.
        recipient: Who is receiving the data (from ExportRecipientMixin).
        filters_dict: Optional dict of filter parameters for audit.
        contains_pii: Whether the export contains individual client data
                      (record IDs, names, per-client rows). Defaults to True
                      (deny-by-default). Aggregate-only exports must explicitly
                      set False. Used by download_export() for defense-in-depth
                      re-validation — non-admins cannot download PII exports.

    Returns:
        SecureExportLink instance.
    """
    export_dir = settings.SECURE_EXPORT_DIR
    os.makedirs(export_dir, exist_ok=True)

    link_id = uuid.uuid4()
    safe_filename = f"{link_id}_{filename}"
    file_path = os.path.join(export_dir, safe_filename)

    # Write content to file
    mode = "wb" if isinstance(content, bytes) else "w"
    encoding = None if isinstance(content, bytes) else "utf-8"
    with open(file_path, mode, encoding=encoding) as f:
        f.write(content)

    expiry_hours = getattr(settings, "SECURE_EXPORT_LINK_EXPIRY_HOURS", 24)
    # PM individual exports are ALWAYS elevated (delay + admin notification)
    # to add friction for PII access. Other exports use the standard threshold.
    from apps.programs.models import UserProgramRole

    creator_is_pm = UserProgramRole.objects.filter(
        user=request.user, role=ROLE_PROGRAM_MANAGER, status="active"
    ).exists()
    is_elevated = (
        client_count >= 100
        or includes_notes
        or (contains_pii and creator_is_pm)
    )
    link = SecureExportLink.objects.create(
        id=link_id,
        created_by=request.user,
        expires_at=timezone.now() + timedelta(hours=expiry_hours),
        export_type=export_type,
        filters_json=json.dumps(filters_dict or {}),
        client_count=client_count,
        includes_notes=includes_notes,
        contains_pii=contains_pii,
        recipient=recipient,
        filename=filename,
        file_path=file_path,
        is_elevated=is_elevated,
    )

    if is_elevated:
        _notify_admins_elevated_export(link, request)

    return link


def _program_scope(form, user):
    """Return (programs, totals_only, refusal) for a valid Build a Report form.

    One row per score is only for a manager's own program. Everyone else, and
    every report on several programs, gets totals only.
    """
    program = form.cleaned_data["program"]
    if program is None:
        if not can_create_export(user, "metrics"):
            return [], True, HttpResponseForbidden(
                _("You do not have permission to export data."))
        return list(get_manageable_programs(user)), True, None
    if not can_create_export(user, "metrics", program=program):
        return [], True, HttpResponseForbidden(
            _("You do not have permission to export data for this program."))
    return [program], is_aggregate_only_user(user, program=program), None


@login_required
@requires_permission("report.program_report", allow_admin=True)
def export_form(request):
    """
    GET  — display the export filter form.
    POST — validate, query metric values, and return a CSV download.

    Access: admin (any program), program_manager or executive (their programs).
    Enforced by @requires_permission("report.program_report").
    """
    is_aggregate = is_aggregate_only_user(request.user)
    is_pm_export = not is_aggregate and not request.user.is_admin

    def _template_previews(bound_form):
        if "report_template" not in bound_form.fields:
            return ReportTemplate.objects.none()
        return (
            bound_form.fields["report_template"].queryset
            .prefetch_related("breakdowns__custom_field")
            .order_by("name")
        )

    # Show admin hint when templates exist but none are linked to programs
    show_template_hint = (
        request.user.is_admin
        and ReportTemplate.objects.exists()
    )

    delay_minutes = getattr(settings, "ELEVATED_EXPORT_DELAY_MINUTES", 10)

    if request.method != "POST":
        form = MetricExportForm(user=request.user)
        # Only show hint if the dropdown is actually hidden
        hint = show_template_hint and "report_template" not in form.fields
        return render(request, "reports/export_form.html", {
            "form": form,
            "is_aggregate_only": is_aggregate,
            "is_pm_export": is_pm_export,
            "delay_minutes": delay_minutes,
            "template_preview_items": _template_previews(form),
            "show_template_hint": hint,
        })

    # If preview=1 is set, delegate to the preview view
    if request.POST.get("preview") == "1":
        from .preview_views import adhoc_report_preview
        return adhoc_report_preview(request)

    form = MetricExportForm(request.POST, user=request.user)
    if not form.is_valid():
        hint = show_template_hint and "report_template" not in form.fields
        return render(request, "reports/export_form.html", {
            "form": form,
            "is_aggregate_only": is_aggregate,
            "is_pm_export": is_pm_export,
            "delay_minutes": delay_minutes,
            "template_preview_items": _template_previews(form),
            "show_template_hint": hint,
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
            "is_pm_export": is_pm_export,
            "delay_minutes": delay_minutes,
        })

    export_format = form.cleaned_data["format"]
    recipient = form.get_recipient_display()
    date_from, date_to = report["date_from"], report["date_to"]
    safe_name = sanitise_filename(str(report["program_name"]).replace(" ", "_"))
    filename = f"outcome_report_{safe_name}_{date_from}_{date_to}"
    if export_format == "csv":
        content, filename = to_csv(report), f"{filename}.csv"
    else:
        content = render_html_string("reports/html_outcome_report.html", report)
        if export_format == "pdf" and is_pdf_available():
            content, filename = html_to_pdf(content), f"{filename}.pdf"
        else:
            filename = f"{filename}.html"

    details = {
        "program": str(report["program_name"]),
        "metrics": [m.name for m in form.cleaned_data["metrics"]],
        "date_from": str(date_from),
        "date_to": str(date_to),
    }
    if report["breakdowns"]:
        details["grouped_by"] = [str(b["label"]) for b in report["breakdowns"]]

    # Save to file and create secure download link
    try:
        link = _save_export_and_create_link(
            request=request,
            content=content,
            filename=filename,
            export_type="metrics",
            client_count=report["exact_people"],
            includes_notes=False,
            recipient=recipient,
            filters_dict=details,
            contains_pii=not totals_only,
        )
    except Exception:
        logger.exception("Failed to save metric export file")
        from django.contrib import messages
        messages.error(request, "Something went wrong saving the export. Please try again or contact support.")
        return render(request, "reports/export_form.html", {
            "form": form,
            "export_error": True,
            "is_aggregate_only": is_aggregate,
            "is_pm_export": is_pm_export,
            "delay_minutes": delay_minutes,
        })

    # Audit log with recipient tracking
    try:
        AuditLog.objects.using("audit").create(
            event_timestamp=timezone.now(),
            user_id=request.user.pk,
            user_display=request.user.display_name,
            action="export",
            resource_type="metric_report",
            ip_address=_get_client_ip(request),
            is_demo_context=getattr(request.user, "is_demo", False),
            metadata={
                **details,
                "all_programs": form.is_all_programs,
                "total_clients": report["measured"],
                "export_mode": "aggregate" if totals_only else "individual",
                "recipient": recipient,
                "secure_link_id": str(link.id),
            },
        )
    except Exception:
        logger.exception("Failed to create audit log for metric export")

    download_url = request.build_absolute_uri(
        reverse("reports:download_export", args=[link.id])
    )
    download_path = reverse("reports:download_export", args=[link.id])
    return render(request, "reports/export_link_created.html", {
        "link": link,
        "download_url": download_url,
        "download_path": download_path,
        "program_name": str(report["program_name"]),
        "export_format": export_format,
    })


def _get_client_or_403(request, client_id):
    """Return client if user has access via program roles, otherwise None.

    Delegates to the shared canonical implementation.
    """
    from apps.programs.access import get_client_or_403
    return get_client_or_403(request, client_id)


@login_required
@requires_permission("metric.view_individual")
def client_analysis(request, client_id):
    """Show progress charts for a client's metric data.

    Requires metric.view_individual permission — executives (DENY) cannot
    access individual metric charts. Staff and PMs see metrics for clinical
    purposes through this in-app view.
    """
    client = _get_client_or_403(request, client_id)
    if client is None:
        return HttpResponseForbidden("You do not have access to this client.")

    # Get user's accessible programs (respects CONF9 context switcher)
    from apps.programs.access import build_program_display_context, get_visible_program_ids
    active_ids = getattr(request, "active_program_ids", None)
    user_program_ids = get_visible_program_ids(request.user, client, active_ids)
    program_ctx = build_program_display_context(request.user, active_ids)

    # Date range filter — parse query parameters
    date_from = request.GET.get("date_from", "")
    date_to = request.GET.get("date_to", "")
    timeframe = request.GET.get("timeframe", "")
    date_from_obj = None
    date_to_obj = None

    # Quick-select timeframes override manual date inputs
    if timeframe == "30d":
        date_from_obj = timezone.now().date() - timedelta(days=30)
    elif timeframe == "3m":
        date_from_obj = timezone.now().date() - timedelta(days=90)
    elif timeframe == "6m":
        date_from_obj = timezone.now().date() - timedelta(days=180)
    elif timeframe == "all":
        pass  # No filtering — show all data
    else:
        # Manual date inputs
        if date_from:
            try:
                date_from_obj = dt.date.fromisoformat(date_from)
            except ValueError:
                pass
        if date_to:
            try:
                date_to_obj = dt.date.fromisoformat(date_to)
            except ValueError:
                pass

    # Get targets with metrics — filtered by user's accessible programs
    # PlanTarget doesn't have a direct program FK, so filter through plan_section.program
    targets = PlanTarget.objects.filter(
        client_file=client, status__in=PlanTarget.ACTIVE_STATUSES
    ).filter(
        Q(plan_section__program_id__in=user_program_ids) | Q(plan_section__program__isnull=True)
    ).select_related("plan_section__program").prefetch_related("metrics")

    chart_data = []
    for target in targets:
        ptm_links = PlanTargetMetric.objects.filter(
            plan_target=target
        ).select_related("metric_def")

        # Get program info from the section for grouping
        section_program = target.plan_section.program if target.plan_section else None
        program_name = section_program.name if section_program else None
        program_colour = section_program.colour_hex if section_program else None

        for ptm in ptm_links:
            metric_def = ptm.metric_def
            # Get recorded values for this metric on this target
            values_qs = MetricValue.objects.filter(
                in_programs(
                    user_program_ids,
                    "progress_note_target__progress_note__author_program"),
                metric_def=metric_def,
                progress_note_target__plan_target=target,
                progress_note_target__progress_note__client_file=client,
                progress_note_target__progress_note__status="default",
            )

            # Everything goes by the date of service, not the date typed
            values_qs = values_qs.annotate(
                _note_effective=Coalesce(
                    "progress_note_target__progress_note__backdate",
                    "progress_note_target__progress_note__created_at",
                    output_field=DateTimeField(),
                )
            )
            if date_from_obj:
                values_qs = values_qs.filter(_note_effective__date__gte=date_from_obj)
            if date_to_obj:
                values_qs = values_qs.filter(_note_effective__date__lte=date_to_obj)

            values = values_qs.select_related(
                "progress_note_target__progress_note"
            ).order_by("_note_effective", "pk")

            if not values:
                continue

            data_points = []
            for mv in values:
                note = mv.progress_note_target.progress_note
                date = note.effective_date.strftime("%Y-%m-%d")
                try:
                    numeric_val = float(mv.value)
                except (ValueError, TypeError):
                    continue
                data_points.append({"date": date, "value": numeric_val})

            if data_points:
                chart_data.append({
                    "target_name": target.name,
                    "metric_name": metric_def.translated_name,
                    "unit": metric_def.translated_unit or "",
                    "min_value": metric_def.min_value,
                    "max_value": metric_def.max_value,
                    "data_points": data_points,
                    "program_name": program_name,
                    "program_colour": program_colour,
                })

    # Sort by program_name for template {% regroup %} tag
    chart_data.sort(key=lambda c: (c["program_name"] or "", c["target_name"]))

    # Compute active date filter values for the template
    if timeframe in ("30d", "3m", "6m"):
        filter_date_from = date_from_obj.isoformat() if date_from_obj else ""
    else:
        filter_date_from = date_from
    filter_date_to = date_to

    context = {
        "client": client,
        "chart_data": chart_data,
        "active_tab": "analysis",
        "user_role": getattr(request, "user_program_role", None),
        "show_grouping": program_ctx["show_grouping"],
        "show_program_ui": program_ctx["show_program_ui"],
        "filter_date_from": filter_date_from,
        "filter_date_to": filter_date_to,
        "filter_timeframe": timeframe,
    }
    if request.headers.get("HX-Request"):
        return render(request, "reports/_tab_analysis.html", context)
    return render(request, "reports/analysis.html", context)


# ─── Template-driven report generation (DRR: reporting-architecture.md) ─────


@login_required
@requires_permission("report.funder_report", allow_admin=True)
def generate_report_form(request):
    """
    Template-driven report generation.

    GET  — display the form with template dropdown.
    POST — validate, generate report, create secure download link.

    Access: admin, program_manager, executive (their programmes).
    Enforced by @requires_permission("report.funder_report").
    """
    from apps.auth_app.decorators import _get_user_highest_role_any
    from apps.auth_app.permissions import can_access, DENY
    user_role = _get_user_highest_role_any(request.user)
    can_custom_export = (
        user_role is not None and can_access(user_role, "report.program_report") != DENY
    ) or getattr(request.user, "is_admin", False)

    if request.method != "POST":
        form = TemplateExportForm(user=request.user)
        has_templates = form.fields["report_template"].queryset.exists()
        return render(request, "reports/export_template_driven.html", {
            "form": form,
            "has_templates": has_templates,
            "can_custom_export": can_custom_export,
        })

    # If preview=1 is set, delegate to the preview view
    if request.POST.get("preview") == "1":
        from .preview_views import template_report_preview
        return template_report_preview(request)

    form = TemplateExportForm(request.POST, user=request.user)
    if not form.is_valid():
        has_templates = form.fields["report_template"].queryset.exists()
        return render(request, "reports/export_template_driven.html", {
            "form": form,
            "has_templates": has_templates,
            "can_custom_export": can_custom_export,
        })

    template = form.cleaned_data["report_template"]
    date_from = form.cleaned_data["date_from"]
    date_to = form.cleaned_data["date_to"]
    period_label = form.cleaned_data.get("period_label", f"{date_from} to {date_to}")
    export_format = form.cleaned_data["format"]
    recipient = form.get_recipient_display()

    from .export_engine import generate_template_report
    try:
        content, filename, client_count = generate_template_report(
            template=template,
            date_from=date_from,
            date_to=date_to,
            period_label=period_label,
            user=request.user,
            export_format=export_format,
            request=request,
        )
    except Exception:
        logger.exception("Failed to generate template report")
        from django.contrib import messages
        messages.error(
            request,
            _("Something went wrong generating the report. Please try again."),
        )
        return render(request, "reports/export_template_driven.html", {
            "form": form,
            "has_templates": True,
        })

    link = _save_export_and_create_link(
        request=request,
        content=content,
        filename=filename,
        export_type="standard_report",
        client_count=client_count,
        includes_notes=False,
        recipient=recipient,
        filters_dict={
            "template": template.name,
            "partner": template.partner.name,
            "period": period_label,
            "date_from": str(date_from),
            "date_to": str(date_to),
        },
        contains_pii=False,
    )

    AuditLog.objects.using("audit").create(
        event_timestamp=timezone.now(),
        user_id=request.user.pk,
        user_display=request.user.display_name,
        action="export",
        resource_type="template_report",
        ip_address=_get_client_ip(request),
        is_demo_context=getattr(request.user, "is_demo", False),
        metadata={
            "template": template.name,
            "partner": template.partner.name,
            "period": period_label,
            "date_from": str(date_from),
            "date_to": str(date_to),
            "format": export_format,
            "recipient": recipient,
            "secure_link_id": str(link.id),
        },
    )

    download_url = request.build_absolute_uri(
        reverse("reports:download_export", args=[link.id])
    )
    download_path = reverse("reports:download_export", args=[link.id])
    return render(request, "reports/export_link_created.html", {
        "link": link,
        "download_url": download_url,
        "download_path": download_path,
        "program_name": template.partner.translated_name,
        "export_format": export_format,
    })


@login_required
@requires_permission("report.funder_report", allow_admin=True)
def template_period_options(request):
    """
    HTMX endpoint: return period dropdown + template details for a selected template.

    Called when the user changes the template dropdown on the generate
    report form. Returns an HTML fragment injected into #period-panel.
    """
    template_id = request.GET.get("report_template")
    if not template_id:
        return HttpResponse("")

    # Scope to templates the user can access (via their programs)
    from .utils import get_manageable_programs
    accessible_programs = get_manageable_programs(request.user)

    try:
        template = (
            ReportTemplate.objects
            .filter(partner__programs__in=accessible_programs)
            .select_related("partner")
            .prefetch_related(
                "report_metrics__metric_definition",
                "breakdowns__custom_field",
                "partner__programs",
            )
            .distinct()
            .get(pk=template_id, is_active=True)
        )
    except ReportTemplate.DoesNotExist:
        return HttpResponse("")

    period_choices = build_period_choices(template)
    programs = template.partner.get_programs()
    metrics = template.report_metrics.all().order_by("sort_order")
    breakdowns = template.breakdowns.all().order_by("sort_order")

    return render(request, "reports/_period_options.html", {
        "template": template,
        "period_choices": period_choices,
        "programs": programs,
        "metrics": metrics,
        "breakdowns": breakdowns,
    })


@login_required
@requires_permission("report.program_report", allow_admin=True)
def adhoc_template_autofill(request):
    """
    HTMX endpoint: return template auto-fill data for the ad-hoc export form.

    When a template is selected in /reports/export/, this returns a JSON
    response with metric definition IDs to check.
    """
    from .models import ReportMetric as RM
    from .utils import get_manageable_programs

    template_id = request.GET.get("template_id")
    if not template_id:
        return HttpResponse(
            json.dumps({"metric_ids": [], "partner_name": ""}),
            content_type="application/json",
        )

    # Scope to templates the user can access (via their programs)
    accessible_programs = get_manageable_programs(request.user)

    try:
        template = (
            ReportTemplate.objects
            .filter(partner__programs__in=accessible_programs)
            .select_related("partner")
            .distinct()
            .get(pk=template_id, is_active=True)
        )
    except ReportTemplate.DoesNotExist:
        return HttpResponse(
            json.dumps({"metric_ids": [], "partner_name": ""}),
            content_type="application/json",
        )

    report_metrics = RM.objects.filter(
        report_template=template,
    ).select_related("metric_definition")

    metric_ids = [rm.metric_definition_id for rm in report_metrics]

    return HttpResponse(
        json.dumps({
            "metric_ids": metric_ids,
            "partner_name": template.partner.translated_name,
        }),
        content_type="application/json",
    )


# ─── Secure link views ──────────────────────────────────────────────


def _blocked_since_export(user, link):
    """True if the file may show a client this user is now blocked from.

    New files leave blocked clients out, so only a block made after the file
    matters. A file about one client names that client in its filters. Any
    other file with client data might include them, so it is refused.
    """
    from apps.clients.models import ClientAccessBlock

    blocks = ClientAccessBlock.objects.filter(user=user, is_active=True)
    if link.export_type == "individual_client":
        try:
            client_id = json.loads(link.filters_json or "{}").get("client_id")
        except (TypeError, ValueError):
            client_id = None
        if client_id:
            return blocks.filter(client_file_id=client_id).exists()
    return blocks.filter(created_at__gte=link.created_at).exists()


@login_required
def download_export(request, link_id):
    """
    Serve an export file if the secure link is still valid.

    The export creator can download their own link. Admins can download
    other people's aggregate exports (for oversight), but exports that
    contain individual client data go to their creator only.
    Every download is logged with who actually downloaded the file.

    Defense-in-depth: exports containing PII (individual client data) require
    admin or PM access at download time, even if the creator originally had
    permission. This guards against role changes between creation and download.
    """
    link = get_object_or_404(SecureExportLink, id=link_id)

    # Permission: the creator can download their own export. Admins can
    # download other people's exports only when they hold no client data
    # (aggregate). Exports with client names go to their creator only.
    is_creator = request.user == link.created_by
    can_download = is_creator or (request.user.is_admin and not link.contains_pii)
    if not can_download:
        return HttpResponseForbidden("You do not have permission to download this export.")

    # Defense-in-depth: re-validate PII access at download time.
    # Only admins and PMs may download exports containing individual client
    # data. This catches: (1) legacy links, (2) role demotions between
    # export creation and download.
    if link.contains_pii and not can_download_pii_export(request.user):
        logger.warning(
            "Blocked non-PM/non-admin download of PII export link=%s user=%s",
            link.id, request.user.pk,
        )
        return HttpResponseForbidden(
            "This export contains individual client data. "
            "Only program managers and administrators can download it."
        )

    # A session report with names may only be downloaded by someone who
    # still manages that program (catches role changes since creation).
    if link.contains_pii and link.export_type == "session_report":
        try:
            program_id = json.loads(link.filters_json or "{}").get("program_id")
        except (TypeError, ValueError):
            program_id = None
        from apps.programs.models import Program
        program = Program.objects.filter(pk=program_id).first() if program_id else None
        if program is None or is_aggregate_only_user(request.user, program=program):
            logger.warning(
                "Blocked session report download by non-manager link=%s user=%s",
                link.id, request.user.pk,
            )
            return HttpResponseForbidden(
                "This report contains participant names. "
                "Only the program's manager can download it."
            )

    # Someone blocked from a client since the file was made must not open it
    if link.contains_pii and _blocked_since_export(request.user, link):
        logger.warning(
            "Blocked export download after an access block link=%s user=%s",
            link.id, request.user.pk,
        )
        return HttpResponseForbidden(
            _("You no longer have access to everything in this file. "
              "Please create a new one.")
        )

    # Check link validity (revoked / expired)
    if not link.is_valid():
        reason = "revoked" if link.revoked else "expired"
        return render(request, "reports/export_link_expired.html", {
            "reason": reason,
        })

    # Elevated exports have a delay before download is available
    if link.is_elevated and not link.is_available:
        return render(request, "reports/export_link_pending.html", {
            "link": link,
            "available_at": link.available_at,
            "delay_minutes": getattr(settings, "ELEVATED_EXPORT_DELAY_MINUTES", 10),
        })

    # Check file exists separately (ephemeral storage may lose files)
    if not link.file_exists:
        return render(request, "reports/export_link_expired.html", {
            "reason": "missing",
        })

    # Path traversal defence — verify file is within SECURE_EXPORT_DIR
    real_path = os.path.realpath(link.file_path)
    real_export_dir = os.path.realpath(settings.SECURE_EXPORT_DIR)
    if not real_path.startswith(real_export_dir + os.sep):
        return HttpResponseForbidden("Invalid file path.")

    # Atomic update to prevent race condition on download_count
    updated = SecureExportLink.objects.filter(pk=link.pk).update(
        download_count=F("download_count") + 1,
        last_downloaded_at=timezone.now(),
        last_downloaded_by=request.user,
    )

    # Audit log the download (separate from creation audit)
    AuditLog.objects.using("audit").create(
        event_timestamp=timezone.now(),
        user_id=request.user.pk,
        user_display=request.user.display_name,
        action="export",
        resource_type="export_download",
        ip_address=_get_client_ip(request),
        is_demo_context=getattr(request.user, "is_demo", False),
        metadata={
            "link_id": str(link.id),
            "created_by": link.created_by.display_name,
            "export_type": link.export_type,
            "client_count": link.client_count,
        },
    )

    # Serve file — FileResponse handles proper streaming and cleanup
    response = FileResponse(
        open(link.file_path, "rb"),
        as_attachment=True,
        filename=link.filename,
    )
    return response


@login_required
@admin_required
def manage_export_links(request):
    """
    Admin view: list all active and recent secure export links.

    Shows link status, download counts, and revocation controls.
    """

    # Show active links + recently expired (last 7 days)
    cutoff = timezone.now() - timedelta(days=7)
    links = SecureExportLink.objects.filter(
        created_at__gte=cutoff,
    ).select_related("created_by", "last_downloaded_by", "revoked_by")

    # Identify pending elevated exports (still in delay window, not revoked/expired)
    pending_elevated = [
        link for link in links
        if link.is_elevated and not link.revoked
        and not link.is_available
        and link.is_valid()
    ]

    return render(request, "reports/manage_export_links.html", {
        "links": links,
        "pending_elevated": pending_elevated,
    })


@login_required
def team_meeting_view(request):
    """Staff activity summary for team meetings — PM/admin only.

    Groups recent activity (notes, meetings, comms) by staff member.
    Shows last 7 days by default, configurable to 14 or 30.
    """
    from datetime import timedelta

    from django.db.models import Count, Max, Q

    from apps.auth_app.decorators import _get_user_highest_role
    from apps.programs.models import UserProgramRole, Program
    from apps.programs.access import get_user_program_ids
    from apps.notes.models import ProgressNote
    from apps.communications.models import Communication
    from apps.events.models import Meeting

    # Check PM/admin permission
    role = _get_user_highest_role(request.user)
    if ROLE_RANK.get(role, 0) < ROLE_RANK.get(ROLE_PROGRAM_MANAGER, 99):
        if not getattr(request.user, "is_admin", False):
            return HttpResponseForbidden(_("This view is for program managers only."))

    # Get accessible programs
    user_program_ids = list(get_user_program_ids(request.user))
    accessible_programs = Program.objects.filter(pk__in=user_program_ids, status="active")

    # Date range filter
    days = request.GET.get("days", "7")
    try:
        days = int(days)
    except (ValueError, TypeError):
        days = 7
    if days not in (7, 14, 30):
        days = 7
    cutoff = timezone.now() - timedelta(days=days)

    # Program filter
    program_filter = request.GET.get("program", "")
    if program_filter:
        try:
            filter_program_ids = [int(program_filter)]
            # Ensure the user has access to this program
            filter_program_ids = [pid for pid in filter_program_ids if pid in user_program_ids]
        except (ValueError, TypeError):
            filter_program_ids = user_program_ids
    else:
        filter_program_ids = user_program_ids

    # Get staff members in filtered programs (exclude demo users)
    staff_roles = UserProgramRole.objects.filter(
        program_id__in=filter_program_ids,
        role__in=[ROLE_STAFF, ROLE_PROGRAM_MANAGER],
        status="active",
        user__is_demo=False,
    ).select_related("user", "program").order_by("user__display_name")

    # Deduplicate by user and collect role/program info
    user_map = {}  # user_id -> {user, role_display}
    user_programs_map = {}  # user_id -> [program_name, ...]
    for role_obj in staff_roles:
        uid = role_obj.user.pk
        if uid not in user_map:
            user_map[uid] = {"user": role_obj.user, "role_display": role_obj.get_role_display()}
            user_programs_map[uid] = []
        user_programs_map[uid].append(role_obj.program.name)

    staff_user_ids = list(user_map.keys())

    # Batch aggregation: 3 aggregate queries instead of 7N individual queries
    note_agg = {}
    for row in ProgressNote.objects.filter(
        author_id__in=staff_user_ids,
        author_program_id__in=filter_program_ids,
        created_at__gte=cutoff,
        status="default",
        client_file__is_demo=False,
    ).values("author_id").annotate(
        count=Count("pk"), last_date=Max("created_at"),
    ):
        note_agg[row["author_id"]] = (row["count"], row["last_date"])

    comm_agg = {}
    for row in Communication.objects.filter(
        logged_by_id__in=staff_user_ids,
        author_program_id__in=filter_program_ids,
        created_at__gte=cutoff,
        client_file__is_demo=False,
    ).values("logged_by_id").annotate(
        count=Count("pk"), last_date=Max("created_at"),
    ):
        comm_agg[row["logged_by_id"]] = (row["count"], row["last_date"])

    meeting_agg = {}
    for row in Meeting.objects.filter(
        attendees__in=staff_user_ids,
        event__start_timestamp__gte=cutoff,
    ).values("attendees").annotate(
        count=Count("pk"), last_date=Max("event__start_timestamp"),
    ):
        meeting_agg[row["attendees"]] = (row["count"], row["last_date"])

    # Build activity list from aggregated results
    staff_activity = []
    for uid, info in user_map.items():
        note_count, last_note = note_agg.get(uid, (0, None))
        comm_count, last_comm = comm_agg.get(uid, (0, None))
        meeting_count, last_meeting = meeting_agg.get(uid, (0, None))
        total = note_count + comm_count + meeting_count

        staff_activity.append({
            "user": info["user"],
            "role_display": info["role_display"],
            "programs": user_programs_map.get(uid, []),
            "note_count": note_count,
            "comm_count": comm_count,
            "meeting_count": meeting_count,
            "total_activity": total,
            "last_note": last_note,
            "last_comm": last_comm,
            "last_meeting": last_meeting,
        })

    # Sort: most active first, then alphabetical
    staff_activity.sort(key=lambda x: (-x["total_activity"], x["user"].display_name))

    return render(request, "reports/team_meeting.html", {
        "staff_activity": staff_activity,
        "accessible_programs": accessible_programs,
        "program_filter": program_filter,
        "days": days,
        "cutoff": cutoff,
        "nav_active": "admin",
    })


@login_required
@admin_required
def revoke_export_link(request, link_id):
    """
    Admin action: revoke a secure export link so it can no longer be downloaded.

    POST only. Uses Post/Redirect/Get to avoid resubmit-on-refresh.
    After revocation, the file is also deleted from disk.
    """
    from django.contrib import messages
    from django.http import HttpResponseNotAllowed
    from django.shortcuts import redirect

    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])

    link = get_object_or_404(SecureExportLink, id=link_id)

    if link.revoked:
        messages.info(request, _("This link was already revoked."))
        return redirect("reports:manage_export_links")

    # Revoke the link
    link.revoked = True
    link.revoked_by = request.user
    link.revoked_at = timezone.now()
    link.save(update_fields=["revoked", "revoked_by", "revoked_at"])

    # Delete the file from disk
    if link.file_path and os.path.exists(link.file_path):
        try:
            os.remove(link.file_path)
        except OSError:
            pass  # File gone is acceptable — link is already revoked

    # Audit log the revocation
    AuditLog.objects.using("audit").create(
        event_timestamp=timezone.now(),
        user_id=request.user.pk,
        user_display=request.user.display_name,
        action="update",
        resource_type="export_link_revoked",
        ip_address=_get_client_ip(request),
        is_demo_context=getattr(request.user, "is_demo", False),
        metadata={
            "link_id": str(link.id),
            "created_by": link.created_by.display_name,
            "export_type": link.export_type,
            "client_count": link.client_count,
        },
    )

    messages.success(request, _("Export link revoked successfully."))
    return redirect("reports:manage_export_links")


# ---------------------------------------------------------------------------
# Sessions by Participant report (REP-SESS1)
# ---------------------------------------------------------------------------


@login_required
@requires_permission("report.program_report", allow_admin=True)
def session_report_form(request):
    """
    Sessions by Participant report — session counts, contact hours, modality.

    GET  — display the session report form.
    POST — generate the CSV report and redirect to its secure download link.

    Who gets what:
    - The program manager of the selected program gets the full report with
      participant names, session dates and providers. It is treated like
      other individual-data exports: elevated (download delay) and admins
      are notified.
    - Everyone else who may report on the program (administrators,
      executives, and managers of other programs) gets a counts-only
      version: totals and breakdowns, no names, no dates, small numbers
      suppressed. Being an administrator is not enough to see names.
    """
    from .forms import SessionReportForm
    from .session_report import generate_session_report
    from .session_csv import (
        generate_session_report_csv,
        generate_session_report_summary_csv,
    )

    breadcrumbs = [
        {"url": reverse("reports:export_form"), "label": _("Reports")},
        {"url": "", "label": _("Sessions by Participant")},
    ]

    if request.method != "POST":
        form = SessionReportForm(user=request.user)
        return render(request, "reports/session_report_form.html", {
            "form": form,
            "breadcrumbs": breadcrumbs,
        })

    form = SessionReportForm(request.POST, user=request.user)
    if not form.is_valid():
        return render(request, "reports/session_report_form.html", {
            "form": form,
            "breadcrumbs": breadcrumbs,
        })

    program = form.cleaned_data["program"]
    date_from = form.cleaned_data["date_from"]
    date_to = form.cleaned_data["date_to"]
    recipient = form.get_recipient_display()

    if program is None:
        return HttpResponseForbidden(
            _("Please select a specific program for session reports.")
        )

    # Permission check
    if not can_create_export(request.user, "session_report", program=program):
        return HttpResponseForbidden(
            _("You do not have permission to export data for this program.")
        )

    # Names only for the manager of THIS program. Managing another program,
    # or being an administrator, gives the counts-only version.
    include_names = not is_aggregate_only_user(request.user, program=program)

    # Generate report data
    report_data = generate_session_report(program, date_from, date_to, user=request.user)
    client_count = report_data["summary"]["total_unique_participants"]

    if include_names:
        record_shown(s["client_id"] for s in report_data["sessions"])
        csv_content, filename = generate_session_report_csv(report_data)
    else:
        csv_content, filename = generate_session_report_summary_csv(report_data)

    # Byte-order mark so spreadsheet programs read accented names correctly.
    csv_content = "\ufeff" + csv_content

    link = _save_export_and_create_link(
        request=request,
        content=csv_content,
        filename=filename,
        export_type="session_report",
        client_count=client_count,
        includes_notes=False,
        recipient=recipient,
        filters_dict={
            "report_type": "session_by_participant",
            "program_id": program.pk,
            "program_name": str(program),
            "date_from": str(date_from),
            "date_to": str(date_to),
            "includes_names": include_names,
        },
        contains_pii=include_names,
    )

    # Audit log
    AuditLog.objects.using("audit").create(
        event_timestamp=timezone.now(),
        user_id=request.user.pk,
        user_display=request.user.display_name,
        action="create",
        resource_type="session_report",
        ip_address=_get_client_ip(request),
        is_demo_context=getattr(request.user, "is_demo", False),
        metadata={
            "link_id": str(link.id),
            "program": str(program),
            "date_from": str(date_from),
            "date_to": str(date_to),
            "client_count": client_count,
            "total_sessions": report_data["summary"]["total_sessions"],
            "includes_names": include_names,
            "recipient": recipient,
        },
    )

    from django.contrib import messages
    from django.shortcuts import redirect

    if include_names:
        messages.success(
            request,
            _("Session report generated. %(count)d participants, %(sessions)d sessions.")
            % {"count": client_count, "sessions": report_data["summary"]["total_sessions"]},
        )
    else:
        messages.info(
            request,
            _("You do not manage this program, so this report shows totals only, "
              "with no participant names or dates."),
        )
    return redirect("reports:download_export", link_id=link.pk)
