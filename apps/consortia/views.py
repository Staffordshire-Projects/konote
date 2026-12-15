"""Consortium dashboard views.

Provides the funder/consortium lead view of aggregated data across
partner agencies. Permission tiers:
- is_consortium_lead on ConsortiumMembership: full network view
- Other member agencies: their own published data only
- Agencies that are not members: 404
"""
import csv

from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, render

from apps.consortia.models import ConsortiumMembership, PublishedReport
from apps.reports.csv_utils import sanitise_csv_row, sanitise_filename
from apps.tenants.models import Consortium, ConsortiumRollup


def _get_access(request, consortium_id):
    """Return (consortium, membership, is_lead) or raise Http404.

    Only agencies with an active membership in the consortium may see
    anything about it. Answering 404 (not 403) avoids revealing which
    consortium IDs exist.
    """
    consortium = get_object_or_404(Consortium, pk=consortium_id)
    membership = _get_membership(request, consortium_id)
    if membership is None:
        raise Http404("Consortium not found.")
    return consortium, membership, bool(membership.is_consortium_lead)


def _visible_data(rollup, membership, is_lead):
    """Return the data this agency may see.

    Leads see the network-wide rollup. Regular members see only their
    own agency's most recent published report (never the rollup).
    """
    if is_lead:
        return rollup.data_json if rollup else {}
    return _get_own_agency_data(membership) or {}


@login_required
def dashboard(request, consortium_id):
    """Main consortium dashboard page.

    Leads see aggregated data from the most recent rollup. Regular
    members see their own agency's published data.
    """
    consortium, membership, is_lead = _get_access(request, consortium_id)

    # Get most recent rollup
    rollup = ConsortiumRollup.objects.filter(
        consortium=consortium,
    ).first()

    # Get this agency's own published reports
    own_reports = PublishedReport.objects.filter(
        membership=membership,
    ).order_by("-period_start")[:5]

    context = {
        "consortium": consortium,
        "rollup": rollup,
        "rollup_data": _visible_data(rollup, membership, is_lead),
        "is_consortium_lead": is_lead,
        "own_reports": own_reports,
        "membership": membership,
    }
    return render(request, "consortia/dashboard.html", context)


@login_required
def dashboard_data(request, consortium_id):
    """API endpoint returning rollup data as JSON (for Chart.js)."""
    consortium, membership, is_lead = _get_access(request, consortium_id)

    rollup = ConsortiumRollup.objects.filter(
        consortium=consortium,
    ).first()

    if not rollup:
        return JsonResponse({"error": "No rollup data available."}, status=404)

    return JsonResponse(_visible_data(rollup, membership, is_lead))


@login_required
def export_csv(request, consortium_id):
    """Export the data this agency may see as CSV."""
    consortium, membership, is_lead = _get_access(request, consortium_id)

    rollup = ConsortiumRollup.objects.filter(
        consortium=consortium,
    ).first()

    if not rollup:
        return HttpResponse("No data available.", status=404)

    data = _visible_data(rollup, membership, is_lead)

    filename = sanitise_filename(
        f"{consortium.name} - {rollup.period_start} to {rollup.period_end}"
    )

    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = f'attachment; filename="{filename}.csv"'

    writer = csv.writer(response)

    # Service stats
    writer.writerow(sanitise_csv_row(["Service Statistics"]))
    writer.writerow(sanitise_csv_row(["Metric", "Value"]))
    stats = data.get("service_stats", {})
    for key, value in stats.items():
        writer.writerow(sanitise_csv_row([key.replace("_", " ").title(), value]))

    writer.writerow([])

    # Demographics
    writer.writerow(sanitise_csv_row(["Demographics"]))
    demographics = data.get("demographics", {})
    for category, rows in demographics.items():
        writer.writerow(sanitise_csv_row([category.replace("_", " ").title()]))
        writer.writerow(sanitise_csv_row(["Category", "Count"]))
        if isinstance(rows, list):
            for row in rows:
                writer.writerow(sanitise_csv_row([row.get("label", ""), row.get("count", "")]))
        writer.writerow([])

    # Outcomes
    writer.writerow(sanitise_csv_row(["Outcomes"]))
    writer.writerow(sanitise_csv_row(["Metric", "Average", "N"]))
    outcomes = data.get("outcomes", {})
    for key, value in outcomes.items():
        if isinstance(value, dict):
            writer.writerow(sanitise_csv_row([
                key.replace("_", " ").title(),
                value.get("average", ""),
                value.get("n", ""),
            ]))

    return response


def _get_membership(request, consortium_id):
    """Get the current agency's membership in a consortium."""
    return ConsortiumMembership.objects.filter(
        consortium_id=consortium_id, is_active=True,
    ).first()


def _get_own_agency_data(membership):
    """Get the most recent published report data for this agency."""
    if not membership:
        return None
    report = PublishedReport.objects.filter(
        membership=membership,
    ).order_by("-published_at").first()
    if report:
        return report.data_json
    return None
