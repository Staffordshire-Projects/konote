"""Results for totals-only reports: first and latest scores, never a "rate"
of people who reached the top of a scale.

Every function that returns something to show has already hidden small groups.
"""
from django.utils.translation import gettext as _

from .suppression import (
    SMALL_CELL_THRESHOLD, cells_to_hide, is_small, protect_share,
    suppress_small_cell, suppressed,
)


def to_number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def scores_by_person(people):
    """Turn each person's answers into scores, one per note, oldest first.

    When two goals use the same measure in one note, their average is used.
    """
    scores = {}
    for client_id, notes in people.items():
        series = []
        for answers in notes:
            numbers = [n for n in map(to_number, answers) if n is not None]
            if numbers:
                series.append(sum(numbers) / len(numbers))
        if series:
            scores[client_id] = series
    return scores


def latest_successes(metric_def, people):
    """Return the people whose latest answer counts as a success."""
    good = set(metric_def.achievement_success_values or [])
    return {
        client_id for client_id, notes in people.items()
        if notes and good.intersection(notes[-1])
    }


def _mean(numbers):
    return sum(numbers) / len(numbers)


class _Result:
    """Exact figures for one measure and one set of people."""

    def __init__(self, metric_def, people):
        self.metric_def = metric_def
        self.is_answer = metric_def.metric_type == "achievement"
        if self.is_answer:
            self.measured = len(people)
            self.part = len(latest_successes(metric_def, people))
        else:
            scores = scores_by_person(people)
            self.measured = len(scores)
            self.twice = [series for series in scores.values() if len(series) > 1]

    def is_small(self, threshold):
        if is_small(self.measured, threshold):
            return True
        if self.is_answer:
            return is_small(self.part, threshold) or is_small(
                self.measured - self.part, threshold)
        return is_small(len(self.twice), threshold)

    def row(self, threshold, hidden=False):
        """Return the figures as text, with anything small already hidden."""
        row = {
            "name": self.metric_def.translated_name,
            "metric_id": self.metric_def.pk,
            "is_answer": self.is_answer,
            "lower_is_better": not self.metric_def.higher_is_better,
            "measured": suppress_small_cell(self.measured, threshold),
        }
        hide_all = hidden or is_small(self.measured, threshold)
        if hidden and not is_small(self.measured, threshold):
            row["measured"] = suppressed()
        if self.is_answer:
            row["success"], row["percent"] = (
                (suppressed(), suppressed()) if hide_all
                else protect_share(self.part, self.measured, threshold)
            )
            return row
        count = len(self.twice)
        row["measured_twice"] = (
            suppressed() if hide_all else suppress_small_cell(count, threshold))
        if hide_all or is_small(count, threshold):
            row["first"] = row["latest"] = row["change"] = suppressed()
        elif not count:
            row["first"] = row["latest"] = row["change"] = "—"
        else:
            first = round(_mean([series[0] for series in self.twice]), 1)
            latest = round(_mean([series[-1] for series in self.twice]), 1)
            row["first"], row["latest"] = first, latest
            # From the rounded figures, so that the printed row adds up.
            row["change"] = round(latest - first, 1)
        return row


def _results(answers):
    """Yield a result for each measure that has something to report."""
    for metric_def, people in sorted(
        answers.items(), key=lambda item: item[0].translated_name.lower(),
    ):
        if metric_def.metric_type == "open_text":
            continue
        result = _Result(metric_def, people)
        if result.measured:
            yield result, people


def outcome_rows(answers, threshold=SMALL_CELL_THRESHOLD):
    """One row for each measure, for everyone together."""
    return [result.row(threshold) for result, _people in _results(answers)]


def outcome_rows_by_group(answers, groups, threshold=SMALL_CELL_THRESHOLD):
    """One row for each measure and group of people.

    A group is hidden completely when it is small. Another is hidden with it,
    because the figures for everyone together are also printed.
    """
    rows = []
    for whole, people in _results(answers):
        results = []
        for label, client_ids in groups.items():
            members = set(client_ids)
            results.append((label, _Result(whole.metric_def, {
                client_id: notes for client_id, notes in people.items()
                if client_id in members
            })))
        hidden = cells_to_hide(
            [(label, r.measured, r.is_small(threshold)) for label, r in results],
            threshold,
        )
        for label, result in results:
            if result.measured:
                rows.append({"group": label, **result.row(threshold, label in hidden)})
    return rows


def definitions(outcomes=True):
    """The "What these figures mean" box printed on every totals-only report."""
    lines = [
        _("People served: people the program recorded a contact with, or marked "
          "present at a group session, during the period. Each person is counted "
          "once, and people who have since finished are included."),
        _("New people: people who started in the program for the first time "
          "during the period. Someone who left and came back is not new."),
        _("Contacts: notes written by the program, except unanswered calls and "
          "messages left."),
    ]
    if outcomes:
        lines += [
            _("First and latest average: the average of the first and of the "
              "latest score in the period, for people with at least two scores."),
            _("These results describe change among participants; they do not show "
              "that the program caused it."),
        ]
    return lines


def hiding_note(threshold=SMALL_CELL_THRESHOLD):
    return _("To protect people in small groups, counts under %(n)d are shown as "
             "“< %(n)d”. “Suppressed” marks a figure hidden because it would "
             "reveal a small group.") % {"n": threshold}
