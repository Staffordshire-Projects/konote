"""Build a Report: chosen measures for one program, or for all of them.

``collect`` works out what the screen preview, web page, PDF and spreadsheet
all print. Program managers get one row per score for their own program;
everyone else gets totals only, with small groups hidden.
"""
import csv
import io

from django.db.models.functions import Coalesce
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.admin_settings.standard_codes import report_codes
from apps.notes.models import MetricValue
from apps.programs.access import get_blocked_client_ids

from .csv_utils import sanitise_csv_row
from .demographics import breakdown_groups, parse_grouping_choice
from .export_engine import (
    code_csv_rows, definition_csv_rows, outcome_csv_rows, people_csv_rows, service_csv_rows,
)
from .funder_report import breakdown_table, protected_totals
from .outcomes import definitions, hiding_note, outcome_rows, outcome_rows_by_group
from .service import ServicePeriod
from .suppression import SMALL_CELL_THRESHOLD, suppress_small_cell


def collect(form, programs, user, totals_only):
    """Return everything to print for a valid ``MetricExportForm``."""
    data = form.cleaned_data
    period = ServicePeriod(programs, data["date_from"], data["date_to"], user)
    metrics = list(data["metrics"])
    template = data.get("report_template")
    threshold = template.suppression_threshold if template else SMALL_CELL_THRESHOLD
    grouping = parse_grouping_choice("" if template else data.get("group_by", ""))

    answers = period.answers(metrics)
    measured = {client_id for people in answers.values() for client_id in people}
    served = period.served_ids()
    wants_groups = bool(template and template.breakdowns.exists()) or grouping[0] != "none"
    groups = []
    if wants_groups and not period.confidential:
        groups = breakdown_groups(served | measured, period.date_to, template, grouping)

    rows = [] if totals_only or not metrics else _individual_rows(
        period, metrics, user, groups)
    return {
        "program_name": (
            _("All Programs — Organisation Summary") if form.is_all_programs
            else period.programs[0].translated_name),
        "date_from": period.date_from,
        "date_to": period.date_to,
        "metric_names": [metric.translated_name for metric in metrics],
        "generated_at": timezone.localtime(),
        "generated_by": user.display_name,
        "totals_only": totals_only,
        "service": protected_totals(period, threshold),
        "measured": suppress_small_cell(len(measured), threshold),
        "exact_people": len(served | measured),
        "people": [
            breakdown_table(label, {
                name: served.intersection(ids) for name, ids in people.items()
            }, threshold)
            for label, people in groups
        ],
        "outcomes": outcome_rows(answers, threshold),
        "breakdowns": [
            {"label": label, "rows": outcome_rows_by_group(answers, people, threshold)}
            for label, people in groups if answers
        ],
        "breakdowns_withheld": wants_groups and period.confidential,
        "codes": report_codes(period, metrics, threshold),
        "rows": rows,
        "row_group_label": groups[0][0] if len(groups) == 1 else "",
        "definitions": definitions(),
        "hiding_note": hiding_note(threshold),
    }


def _individual_rows(period, metrics, user, groups):
    """One row per score, for the manager of this program."""
    group_of = {}
    if len(groups) == 1:
        group_of = {
            client_id: label for label, ids in groups[0][1].items() for client_id in ids
        }
    note = "progress_note_target__progress_note"
    values = MetricValue.objects.filter(
        metric_def__in=metrics, **{f"{note}__in": period.notes()},
    ).exclude(value="").exclude(
        **{f"{note}__client_file_id__in": get_blocked_client_ids(user)},
    ).select_related(
        "metric_def", "progress_note_target__plan_target",
        f"{note}__client_file", f"{note}__author",
    ).order_by(Coalesce(f"{note}__backdate", f"{note}__created_at"), "pk")
    rows = []
    for value in values:
        entry = value.progress_note_target
        rows.append({
            "record_id": entry.progress_note.client_file.record_id,
            "goal_name": entry.plan_target.name if entry.plan_target else "",
            "metric_name": value.metric_def.translated_name,
            "value": value.value,
            "date": entry.progress_note.effective_date.strftime("%Y-%m-%d"),
            "author": entry.progress_note.author.display_name,
            "group": group_of.get(entry.progress_note.client_file_id, _("Unknown")),
        })
    return rows


def to_csv(report):
    rows = [
        [_("Program"), report["program_name"]],
        [_("Period"), str(report["date_from"]), str(report["date_to"])],
        [_("Generated"), report["generated_at"].strftime("%Y-%m-%d"), report["generated_by"]],
        [],
    ]
    rows += service_csv_rows(report["service"])
    rows.append([])
    for table in report["people"]:
        rows += people_csv_rows(table)
    if report["outcomes"]:
        rows += [[_("People with a result"), report["measured"]], []]
        rows += outcome_csv_rows(report["outcomes"]) + [[]]
    elif report["metric_names"]:
        rows += [[_("No results were recorded in this period.")], []]
    if report["breakdowns_withheld"]:
        rows += [[_("A confidential program is included, so its people are not "
                    "broken down by age or any other characteristic.")], []]
    for breakdown in report["breakdowns"]:
        rows += outcome_csv_rows(breakdown["rows"], breakdown["label"]) + [[]]
    rows += code_csv_rows(report["codes"])
    if report["rows"]:
        group = [report["row_group_label"]] if report["row_group_label"] else []
        rows.append(group + [
            _("Client Record ID"), _("Goal"), _("Metric Name"), _("Value"),
            _("Date"), _("Author"),
        ])
        for row in report["rows"]:
            rows.append(([row["group"]] if group else []) + [
                row["record_id"], row["goal_name"], row["metric_name"],
                row["value"], row["date"], row["author"],
            ])
        rows.append([])
    rows += definition_csv_rows(report["definitions"], report["hiding_note"])
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    for row in rows:
        writer.writerow(sanitise_csv_row(row))
    return buffer.getvalue()
