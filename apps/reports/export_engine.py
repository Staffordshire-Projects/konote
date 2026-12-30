"""The standard report: a template, a period, and totals only.

``collect_report`` works out every figure once, with small groups already
hidden. The screen preview, web page, PDF and spreadsheet all print what it
returns, so the same report never differs by format.
"""
import csv
import io
from datetime import datetime, time

from django.utils import timezone
from django.utils.translation import gettext as _

from .aggregation import metric_table
from .csv_utils import sanitise_csv_row, sanitise_filename
from .funder_report import organisation_name, program_report, protected_totals
from .outcomes import definitions, hiding_note
from .service import ServicePeriod
from .suppression import is_small, suppressed


def collect_report(template, date_from, date_to, period_label, user):
    """Return (everything to print, exact number of people served)."""
    programs = list(template.partner.get_programs())
    threshold = template.suppression_threshold
    report_metrics = list(
        template.report_metrics.select_related("metric_definition").order_by("sort_order")
    )
    reports = []
    for program in programs:
        period = ServicePeriod([program], date_from, date_to, user)
        report = program_report(period, template, report_metrics)
        report["metric_table"] = metric_table(period, template, report_metrics)
        reports.append(report)

    everything = ServicePeriod(programs, date_from, date_to, user)
    return {
        "partner_name": template.partner.translated_name,
        "template_name": template.name,
        "organisation_name": organisation_name(),
        "period_label": period_label,
        "date_from": date_from,
        "date_to": date_to,
        "generated_at": timezone.localtime(),
        "generated_by": getattr(user, "display_name", ""),
        "programs": reports,
        "totals": _overall(everything, reports, threshold) if len(reports) > 1 else None,
        "sections": list(template.sections.order_by("sort_order")),
        "definitions": definitions(),
        "hiding_note": hiding_note(threshold),
    }, len(everything.served_ids())


def _overall(everything, reports, threshold):
    """Figures for all programs together, counting each person once.

    A figure hidden for one program is hidden here too, because subtracting
    the other programs from the total would reveal it.
    """
    totals = protected_totals(everything, threshold)
    exact = everything.totals()
    for key in totals:
        if any(isinstance(report["service"].get(key), str) for report in reports):
            if not is_small(exact[key] or 0, threshold):
                totals[key] = suppressed()
    return totals


def generate_template_report(template, date_from, date_to, period_label,
                             user, export_format, request=None):
    """Return (content, file name, exact number of people served)."""
    report, client_count = collect_report(
        template, date_from, date_to, period_label, user)
    name = "Report_{}_{}".format(
        sanitise_filename(template.partner.name.replace(" ", "_")),
        sanitise_filename(period_label.replace(" ", "_")),
    )
    if export_format == "csv":
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        for row in report_csv_rows(report):
            writer.writerow(sanitise_csv_row(row))
        return buffer.getvalue(), f"{name}.csv", client_count

    from .chart_utils import generate_metric_charts
    from .pdf_utils import html_to_pdf, is_pdf_available, render_html_string

    for program in report["programs"]:
        program["charts"] = generate_metric_charts(program["metric_table"])
    html = render_html_string(
        template.html_template_name or "reports/html_report.html", report)
    if export_format == "pdf" and is_pdf_available():
        return html_to_pdf(html), f"{name}.pdf", client_count
    return html, f"{name}.html", client_count


SERVICE_LABELS = [
    ("served", lambda: _("People served")),
    ("new", lambda: _("New people")),
    ("contacts", lambda: _("Contacts")),
    ("attempts", lambda: _("Unanswered calls and messages left")),
    ("sessions", lambda: _("Group sessions")),
    ("attendances", lambda: _("Attendances at group sessions")),
    ("average_attendance", lambda: _("Average attendance per session")),
]


def service_csv_rows(service):
    return [
        [label(), service[key]] for key, label in SERVICE_LABELS if key in service
    ]


def people_csv_rows(table):
    """People counted by group, followed by a blank row."""
    return (
        [[table["label"], _("People"), _("Percentage")]]
        + [[row["label"], row["count"], row["percent"]] for row in table["rows"]]
        + [[]]
    )


def outcome_csv_rows(rows, group_label=None):
    """Two tables: scores first, then measures answered in words."""
    first = [group_label] if group_label else []
    lines = []
    scores = [row for row in rows if not row["is_answer"]]
    if scores:
        lines.append(first + [
            _("Measure"), _("People measured"), _("People with two or more scores"),
            _("First average"), _("Latest average"), _("Average change"), _("Better when"),
        ])
        for row in scores:
            lines.append(([row["group"]] if first else []) + [
                row["name"], row["measured"], row["measured_twice"], row["first"],
                row["latest"], row["change"],
                _("lower") if row["lower_is_better"] else _("higher"),
            ])
    answers = [row for row in rows if row["is_answer"]]
    if answers:
        if scores:
            lines.append([])
        lines.append(first + [
            _("Result"), _("People measured"), _("People who reached it"), _("Percentage"),
        ])
        for row in answers:
            lines.append(([row["group"]] if first else []) + [
                row["name"], row["measured"], row["success"], row["percent"],
            ])
    return lines


def code_csv_rows(codes):
    """Approved standard codes, each table followed by a blank row."""
    lines = []
    if codes and codes["work"]:
        lines.append([_("Program or measure"), _("Code list"), _("Code"), _("Meaning")])
        lines += [[row["item"], row["list"], row["code"], row["label"]] for row in codes["work"]]
        lines.append([])
    if codes and codes["goals"]:
        lines.append([_("Goals about"), _("Code list"), _("Code"), _("People")])
        lines += [[row["label"], row["list"], row["code"], row["people"]] for row in codes["goals"]]
        lines.append([])
    return lines


def definition_csv_rows(lines, note):
    return [[_("What these figures mean")]] + [[line] for line in lines] + [[note]]


def report_csv_rows(report):
    """The whole standard report as spreadsheet rows."""
    rows = [
        [_("Report"), f"{report['partner_name']} — {report['template_name']}"],
        *([[_("Organization"), report["organisation_name"]]]
          if report["organisation_name"] else []),
        [_("Period"), report["period_label"],
         str(report["date_from"]), str(report["date_to"])],
        [_("Generated"), report["generated_at"].strftime("%Y-%m-%d"), report["generated_by"]],
        [],
    ]
    if report["totals"]:
        rows += [[_("All programs together")]] + service_csv_rows(report["totals"]) + [[]]
    for program in report["programs"]:
        rows += [[_("Program"), program["program_name"]]]
        rows += service_csv_rows(program["service"])
        rows.append([])
        if program["breakdowns_withheld"]:
            rows += [[_("This program is confidential, so its people are not "
                        "broken down by age or any other characteristic.")], []]
        for breakdown in program["breakdowns"]:
            rows += people_csv_rows(breakdown)
        table = program["metric_table"]
        if table:
            rows.append([_("Measure")] + table["groups"])
            for metric in table["rows"]:
                rows.append([metric["label"]] + [c["value"] for c in metric["cells"]])
                rows.append([f"{metric['label']} (n)"] + [c["n"] for c in metric["cells"]])
        elif program["outcomes"]:
            rows += outcome_csv_rows(program["outcomes"])
        else:
            rows.append([_("No results were recorded in this period.")])
        rows.append([])
        rows += code_csv_rows(program["codes"])
    return rows + definition_csv_rows(report["definitions"], report["hiding_note"])


def get_compliance_summary(start_date, end_date):
    """
    Generate a privacy compliance summary for board reports.
    Returns a dict with aggregate counts -- no PII.

    ``start_date`` and ``end_date`` are ``date`` objects.  They are
    converted to timezone-aware ``datetime`` objects internally because
    the underlying model fields (``completed_at``, ``requested_at``) are
    ``DateTimeField``.
    """
    from datetime import timedelta

    from django.db.models import Avg, F

    from apps.clients.models import ErasureRequest

    # Convert date → timezone-aware datetime for DateTimeField queries
    start_dt = timezone.make_aware(datetime.combine(start_date, time.min))
    end_dt = timezone.make_aware(datetime.combine(end_date, time.max))

    # Completed erasure requests in the period
    completed = ErasureRequest.objects.filter(
        status="anonymised",
        completed_at__range=(start_dt, end_dt),
    )
    completed_count = completed.count()

    # Still pending at period end
    pending_at_end = ErasureRequest.objects.filter(
        status="pending",
        requested_at__lte=end_dt,
    ).count()

    if completed_count == 0 and pending_at_end == 0:
        return {"summary_text": _("No privacy requests were received this period.")}

    # Average processing time for completed requests
    avg_days = None
    if completed_count > 0:
        avg_result = completed.annotate(
            processing_time=F("completed_at") - F("requested_at")
        ).aggregate(avg=Avg("processing_time"))["avg"]
        avg_days = avg_result.days if avg_result else 0

    # Check if all completed within 30-day statutory deadline
    overdue_count = 0
    if completed_count > 0:
        overdue_count = completed.filter(
            completed_at__gt=F("requested_at") + timedelta(days=30)
        ).count()

    return {
        "completed_count": completed_count,
        "pending_at_end": pending_at_end,
        "avg_processing_days": avg_days,
        "overdue_count": overdue_count,
        "all_within_deadline": overdue_count == 0,
        "summary_text": _(
            "Privacy requests processed: %(count)d "
            "(average %(days)d days, %(deadline)s)"
        ) % {
            "count": completed_count,
            "days": avg_days or 0,
            "deadline": (
                _("all within statutory deadline")
                if overdue_count == 0
                else _("%(overdue)d exceeded 30-day statutory deadline")
                % {"overdue": overdue_count}
            ),
        } + (
            _(" — %(pending)d still pending at period end")
            % {"pending": pending_at_end}
            if pending_at_end > 0
            else ""
        ),
    }
