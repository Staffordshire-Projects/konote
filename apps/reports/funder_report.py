"""One program's part of the standard report, with small groups hidden."""
from django.utils.translation import get_language, gettext as _
from django.utils.translation import gettext_lazy

from apps.admin_settings.models import InstanceSetting
from apps.admin_settings.standard_codes import report_codes

from .demographics import breakdown_groups, group_clients_by_age
from .outcomes import outcome_rows
from .suppression import is_small, percentage, protect_counts, suppress_small_cell, suppressed

# Used when the report template does not set its own groups.
DEFAULT_AGE_GROUPS = [
    {"min": 0, "max": 12, "label": gettext_lazy("Child (0-12)")},
    {"min": 13, "max": 17, "label": gettext_lazy("Youth (13-17)")},
    {"min": 18, "max": 24, "label": gettext_lazy("Young Adult (18-24)")},
    {"min": 25, "max": 64, "label": gettext_lazy("Adult (25-64)")},
    {"min": 65, "max": 999, "label": gettext_lazy("Senior (65+)")},
]


def organisation_name():
    name = InstanceSetting.get("organization_name", "")
    if (get_language() or "").startswith("fr"):
        name = InstanceSetting.get("organization_name_fr", "") or name
    return name


def protected_totals(period, threshold):
    """Service figures ready to print. Parts that do not apply are left out."""
    exact = period.totals()
    totals = {
        "served": suppress_small_cell(exact["served"], threshold),
        "new": suppress_small_cell(exact["new"], threshold),
        "contacts": exact["contacts"],
    }
    if exact["attempts"]:
        totals["attempts"] = exact["attempts"]
    if exact["sessions"]:
        totals["sessions"] = exact["sessions"]
        totals["attendances"] = exact["attendances"]
        totals["average_attendance"] = exact["average_attendance"]
    if is_small(exact["served"], threshold):
        for key in totals:
            if key not in ("served", "new", "sessions"):
                totals[key] = suppressed()
    return totals


def demographic_groups(period, template=None):
    """Return [(title, {label: [client ids]})] for the people served.

    Confidential programs are never broken down.
    """
    if period.confidential:
        return []
    served = period.served_ids()
    groups = breakdown_groups(served, period.date_to, template) if template else []
    if groups or (template and template.breakdowns.exists()):
        return groups
    by_age = group_clients_by_age(
        list(served), period.date_to, custom_bins=DEFAULT_AGE_GROUPS)
    order = [age_group["label"] for age_group in DEFAULT_AGE_GROUPS] + [_("Unknown")]
    return [(_("Age"), {label: by_age[label] for label in order if label in by_age})]


def breakdown_table(label, groups, threshold):
    """One table of people counted by group, with small groups hidden."""
    counts = [(name, len(ids)) for name, ids in groups.items() if ids]
    total = sum(count for _name, count in counts)
    rows = []
    for name, shown in protect_counts(counts, threshold):
        percent = suppressed() if isinstance(shown, str) else percentage(shown, total)
        rows.append({"label": name, "count": shown, "percent": percent})
    return {"label": label, "rows": rows}


def program_report(period, template=None, report_metrics=()):
    """Everything the standard report prints about one program."""
    program = period.programs[0]
    threshold = template.suppression_threshold if template else 5
    outcomes = []
    metrics = [report_metric.metric_definition for report_metric in report_metrics]
    if not report_metrics:
        answers = period.answers()
        metrics = list(answers)
        outcomes = outcome_rows(answers, threshold)
    return {
        "program_name": program.translated_name,
        "program_description": program.description or "",
        "service": protected_totals(period, threshold),
        "breakdowns": [
            breakdown_table(label, groups, threshold)
            for label, groups in demographic_groups(period, template) if any(groups.values())
        ],
        "breakdowns_withheld": period.confidential,
        "outcomes": outcomes,
        "codes": report_codes(period, metrics, threshold),
    }
