"""The measures a report template asks for, by group of people."""
from django.utils.translation import gettext as _

from .funder_report import demographic_groups
from .outcomes import latest_successes, scores_by_person
from .suppression import (
    cells_to_hide, is_small, protect_share, suppress_small_cell, suppressed,
)

PERCENTAGES = ("percentage", "threshold_percentage")


def _calculate(report_metric, people):
    """Return exact figures: {"n": people counted, "value" or "part"}.

    ``part`` is a number of people out of ``n``; ``value`` is a score.
    """
    metric_def = report_metric.metric_definition
    kind = report_metric.aggregation
    if kind == "count":
        return {"n": len(people), "value": len(people)}
    if metric_def.metric_type == "achievement":
        return {"n": len(people), "part": len(latest_successes(metric_def, people))}

    scores = scores_by_person(people)
    if kind == "average_change":
        changes = [s[-1] - s[0] for s in scores.values() if len(s) > 1]
        return {"n": len(changes),
                "value": round(sum(changes) / len(changes), 1) if changes else None}
    latest = [series[-1] for series in scores.values()]
    if kind in PERCENTAGES or kind == "threshold_count":
        goal = float(report_metric.threshold_value or 0)
        if metric_def.higher_is_better:
            reached = sum(1 for score in latest if score >= goal)
        else:
            reached = sum(1 for score in latest if score <= goal)
        return {"n": len(latest), "part": reached}
    if kind not in ("average", "sum"):
        raise ValueError(f"Unknown aggregation type {kind!r}.")
    if not latest:
        return {"n": 0, "value": None}
    value = sum(latest) if kind == "sum" else sum(latest) / len(latest)
    return {"n": len(latest), "value": round(value, 1)}


def _is_small(figures, threshold):
    if is_small(figures["n"], threshold):
        return True
    return "part" in figures and (
        is_small(figures["part"], threshold)
        or is_small(figures["n"] - figures["part"], threshold)
    )


def _cell(figures, kind, threshold, hidden):
    small = is_small(figures["n"], threshold)
    if hidden or small:
        return {"n": suppress_small_cell(figures["n"], threshold) if small else suppressed(),
                "value": suppressed(), "number": None}
    if "part" in figures:
        count, percent = protect_share(figures["part"], figures["n"], threshold)
        exact = not count.startswith(("<", ">"))
        as_count = kind == "threshold_count"
        number = None
        if exact and figures["n"]:
            number = figures["part"] if as_count else round(
                figures["part"] / figures["n"] * 100, 1)
        return {"n": figures["n"], "value": count if as_count else percent, "number": number}
    value = figures["value"]
    return {"n": figures["n"], "value": "—" if value is None else value, "number": value}


def _how(report_metric):
    """Say how the figure was worked out."""
    kind = report_metric.aggregation
    metric_def = report_metric.metric_definition
    if kind == "count":
        return _("people")
    if metric_def.metric_type == "achievement":
        return _("people who reached it") if kind == "threshold_count" else "%"
    if kind in PERCENTAGES or kind == "threshold_count":
        goal = {"goal": f"{float(report_metric.threshold_value or 0):g}"}
        unit = _("people") if kind == "threshold_count" else "%"
        if metric_def.higher_is_better:
            return f"{unit}, " + _("%(goal)s or higher") % goal
        return f"{unit}, " + _("%(goal)s or lower") % goal
    return {
        "average": _("average"), "sum": _("total"),
        "average_change": _("average change"),
    }[kind]


def metric_table(period, template, report_metrics):
    """Return the template's measures by group, or None when there is nothing to show.

    A measure nobody in this program was scored on is left out.
    """
    if not report_metrics:
        return None
    threshold = template.suppression_threshold
    answers = period.answers([rm.metric_definition for rm in report_metrics])
    people_by_metric = {metric.pk: people for metric, people in answers.items()}
    sections = [groups for _title, groups in demographic_groups(period, template)]
    labels = [str(label) for groups in sections for label in groups]

    rows = []
    for report_metric in report_metrics:
        people = people_by_metric.get(report_metric.metric_definition_id, {})
        kind = report_metric.aggregation
        everyone = _calculate(report_metric, people)
        if not everyone["n"]:
            continue
        cells = [_cell(everyone, kind, threshold, False)]
        for groups in sections:
            figures = [
                (label, _calculate(report_metric, {
                    client_id: people[client_id] for client_id in ids if client_id in people
                }))
                for label, ids in groups.items()
            ]
            hidden = cells_to_hide(
                [(label, f["n"], _is_small(f, threshold)) for label, f in figures], threshold)
            cells += [_cell(f, kind, threshold, label in hidden) for label, f in figures]
        how = _how(report_metric)
        rows.append({
            "label": f"{report_metric.translated_label} ({how})",
            "percent": how.startswith("%"),
            "cells": cells,
        })
    if not rows:
        return None
    return {"groups": [_("Everyone")] + labels, "rows": rows}
