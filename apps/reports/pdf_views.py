"""PDF export views for client progress reports, program outcome reports, and individual client data export."""
import uuid

from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.db.models.functions import Coalesce
from django.http import HttpResponseForbidden
from django.shortcuts import render
from django.utils import timezone

from apps.audit.models import AuditLog
from apps.auth_app.decorators import requires_permission
from apps.clients.models import ClientProgramEnrolment
from apps.events.models import Event
from apps.notes.models import MetricValue, ProgressNote
from apps.plans.models import PlanSection, PlanTarget, PlanTargetMetric
from apps.programs.access import get_visible_program_ids

from . import person_export
from .csv_utils import sanitise_filename
from .forms import IndividualClientExportForm
from .pdf_utils import (
    audit_pdf_export,
    get_pdf_unavailable_reason,
    is_pdf_available,
    render_pdf,
)
from .views import _get_client_ip, _get_client_or_403, _save_export_and_create_link


def _pdf_unavailable_response(request):
    """Return a user-friendly response when PDF generation is unavailable."""
    return render(
        request,
        "reports/pdf_unavailable.html",
        {
            "reason": get_pdf_unavailable_reason(),
        },
        status=503,
    )


@login_required
@requires_permission("metric.view_individual")
def client_progress_pdf(request, client_id):
    """Generate a PDF progress report for an individual client.

    Available to staff (scoped to their programs) and program managers.
    Uses the same permission as client_analysis — if you can see the
    charts in-app, you can generate a PDF of them. Admin-only users
    (no program roles) are blocked by _get_client_or_403().
    """
    if not is_pdf_available():
        return _pdf_unavailable_response(request)

    client = _get_client_or_403(request, client_id)
    if client is None:
        return HttpResponseForbidden("You do not have access to this client.")

    # Same limits as the plan and notes pages: only programs this user may
    # see for this client, plus legacy records that have no program.
    visible_program_ids = get_visible_program_ids(
        request.user, client, getattr(request, "active_program_ids", None),
    )
    own_section = Q(program_id__in=visible_program_ids) | Q(program__isnull=True)
    own_record = Q(author_program_id__in=visible_program_ids) | Q(author_program__isnull=True)

    # Program enrolments
    enrolments = ClientProgramEnrolment.objects.filter(
        client_file=client, status="active", program_id__in=visible_program_ids,
    ).select_related("program")

    # Plan sections and targets
    sections = PlanSection.objects.filter(
        own_section, client_file=client, status="default",
    ).prefetch_related("targets")

    # Build metric tables: for each target, collect metric values
    metric_tables = []
    targets = PlanTarget.objects.filter(
        Q(plan_section__program_id__in=visible_program_ids)
        | Q(plan_section__program__isnull=True),
        client_file=client, status__in=PlanTarget.ACTIVE_STATUSES,
    ).prefetch_related("metrics")

    for target in targets:
        ptm_links = PlanTargetMetric.objects.filter(
            plan_target=target
        ).select_related("metric_def")

        for ptm in ptm_links:
            metric_def = ptm.metric_def
            values = MetricValue.objects.filter(
                Q(progress_note_target__progress_note__author_program_id__in=visible_program_ids)
                | Q(progress_note_target__progress_note__author_program__isnull=True),
                metric_def=metric_def,
                progress_note_target__plan_target=target,
                progress_note_target__progress_note__client_file=client,
                progress_note_target__progress_note__status="default",
            ).select_related(
                "progress_note_target__progress_note__author"
            ).order_by(
                Coalesce(
                    "progress_note_target__progress_note__backdate",
                    "progress_note_target__progress_note__created_at"),
                "pk",
            )

            if not values:
                continue

            rows = []
            for mv in values:
                note = mv.progress_note_target.progress_note
                try:
                    numeric_val = float(mv.value)
                except (ValueError, TypeError):
                    numeric_val = mv.value
                rows.append({
                    "date": note.effective_date.strftime("%Y-%m-%d"),
                    "value": numeric_val,
                    "author": note.author.display_name,
                })

            metric_tables.append({
                "target_name": target.name,
                "metric_name": metric_def.name,
                "unit": metric_def.unit or "",
                "min_value": metric_def.min_value,
                "max_value": metric_def.max_value,
                "rows": rows,
            })

    # Recent progress notes (last 20)
    notes = ProgressNote.objects.filter(
        own_record, client_file=client, status="default",
    ).select_related("author")[:20]

    # Recent events (last 20)
    events = Event.objects.filter(
        own_record, client_file=client, status="default",
    ).select_related("event_type")[:20]

    context = {
        "client": client,
        "enrolments": enrolments,
        "sections": sections,
        "metric_tables": metric_tables,
        "notes": notes,
        "events": events,
        "generated_at": timezone.now(),
        "generated_by": request.user.display_name,
    }

    safe_id = sanitise_filename(client.record_id or str(client.pk))
    filename = f"progress_report_{safe_id}_{timezone.now():%Y-%m-%d}.pdf"

    audit_pdf_export(request, "export", "client_progress_pdf", {
        "client_id": client.pk,
        "record_id": client.record_id,
        "format": "pdf",
    })

    return render_pdf("reports/pdf_client_progress.html", context, filename)


@login_required
@requires_permission("report.data_extract")
def client_export(request, client_id):
    """Export all data for an individual client (PIPEDA data portability).

    Available to program managers (ALLOW in matrix). PMs handle data
    portability requests for clients in their programs. Staff and
    executives are blocked (DENY). Admin-only users without program
    roles are blocked by _get_client_or_403().
    """
    client = _get_client_or_403(request, client_id)
    if client is None:
        return HttpResponseForbidden("You do not have access to this client.")

    client_name = f"{client.first_name} {client.last_name}"
    active = getattr(request, "active_program_ids", None)
    programs = person_export.programs_covered(client, request.user, active)

    if request.method == "POST":
        # Idempotency: reject duplicate POSTs from the same form render.
        # Only enforced when the nonce hidden field is present in the POST
        # (always true in the browser form, not present in direct API calls).
        submitted_nonce = request.POST.get("_export_nonce")
        if submitted_nonce is not None:
            session_key = f"export_nonce_{client_id}"
            expected_nonce = request.session.get(session_key, "")
            if not submitted_nonce or submitted_nonce != expected_nonce:
                form = IndividualClientExportForm()
                nonce = uuid.uuid4().hex
                request.session[session_key] = nonce
                return render(request, "reports/client_export_form.html", {
                    "form": form, "client": client, "client_name": client_name,
                    "duplicate_warning": True, "export_nonce": nonce, "programs": programs,
                })
            # Clear nonce so it can't be reused
            request.session.pop(session_key, None)

        form = IndividualClientExportForm(request.POST)
        if form.is_valid():
            export_format = form.cleaned_data["format"]
            include = form.included_groups()
            recipient = form.get_recipient_display()
            sections = person_export.collect(client, request.user, include, active)
            about = person_export.coverage(client, request.user, include, sections, active)
            exported_by = request.user.display_name

            safe_name = sanitise_filename(client.record_id or str(client.pk))
            date_str = timezone.now().strftime("%Y-%m-%d")

            # Generate file content based on format
            if export_format == "json":
                content = person_export.to_json(sections, about, exported_by)
                filename = f"client_export_{safe_name}_{date_str}.json"
            elif export_format == "csv":
                content = person_export.to_csv(sections, about)
                filename = f"client_export_{safe_name}_{date_str}.csv"
            else:
                # PDF format
                if not is_pdf_available():
                    return _pdf_unavailable_response(request)
                from django.conf import settings as django_settings
                from weasyprint import HTML
                html_string = person_export.to_html(client, sections, about, exported_by)
                base_url = getattr(django_settings, "STATIC_ROOT", None) or "."
                content = HTML(string=html_string, base_url=base_url).write_pdf()
                filename = f"client_export_{safe_name}_{date_str}.pdf"

            # Save to file and create SecureExportLink
            link = _save_export_and_create_link(
                request,
                content=content,
                filename=filename,
                export_type="individual_client",
                client_count=1,
                includes_notes="notes" in include,
                recipient=recipient,
                filters_dict={
                    "client_id": client.pk,
                    "format": export_format,
                    "included": include,
                },
                contains_pii=True,
            )

            # Audit log
            AuditLog.objects.using("audit").create(
                event_timestamp=timezone.now(),
                user_id=request.user.pk,
                user_display=request.user.display_name,
                action="export",
                resource_type="individual_client_export",
                resource_id=client.pk,
                ip_address=_get_client_ip(request),
                is_demo_context=getattr(request.user, "is_demo", False),
                metadata={
                    "client_id": client.pk,
                    "record_id": client.record_id,
                    "format": export_format,
                    "included": include,
                    "recipient": recipient,
                    "delivery": "secure_link",
                    "link_id": str(link.pk),
                },
            )

            return render(request, "reports/client_export_ready.html", {
                "client": client,
                "client_name": client_name,
                "link": link,
            })
    else:
        form = IndividualClientExportForm()

    # Generate nonce for idempotency
    nonce = uuid.uuid4().hex
    request.session[f"export_nonce_{client_id}"] = nonce

    return render(request, "reports/client_export_form.html", {
        "form": form,
        "client": client,
        "client_name": client_name,
        "export_nonce": nonce,
        "programs": programs,
    })
