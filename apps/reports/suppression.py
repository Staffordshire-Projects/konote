"""Hiding small groups in totals-only reports.

A count under five is shown as "< 5", and nothing else about that group is
shown: no average, no percentage. Five follows the CIHI de-identification
guidance; a report template can ask for a higher number.

One hidden group can be worked out by subtracting the others from the total,
so another group is hidden with it. That second group may be large, so it is
labelled "suppressed", never "< 5".

These rules apply to every program, confidential or not.
"""
import math

from django.utils.formats import localize
from django.utils.translation import gettext as _

SMALL_CELL_THRESHOLD = 5


def is_small(count, threshold=SMALL_CELL_THRESHOLD):
    """True for a count of at least one that is too small to print."""
    return 0 < count < threshold


def suppress_small_cell(count, threshold=SMALL_CELL_THRESHOLD):
    """Return the count, or "< 5" when it is too small to print."""
    if isinstance(count, int) and is_small(count, threshold):
        return f"< {threshold}"
    return count


def suppressed():
    """The label for a figure hidden to protect another one."""
    return _("suppressed")


def cells_to_hide(cells, threshold=SMALL_CELL_THRESHOLD):
    """Return the labels to hide in one breakdown whose total is printed.

    ``cells`` is a list of (label, size, small). ``size`` is the number of
    people in the group and ``small`` says the group must be hidden. Groups
    are added, smallest first, until at least two are hidden and together
    they hold enough people that subtraction reveals nobody.
    """
    hidden = {label for label, _size, small in cells if small}
    if not hidden:
        return hidden
    total = sum(size for label, size, _small in cells if label in hidden)
    others = sorted(
        (size, position, label)
        for position, (label, size, _small) in enumerate(cells)
        if label not in hidden and size > 0
    )
    for size, _position, label in others:
        if len(hidden) >= 2 and total >= threshold:
            break
        hidden.add(label)
        total += size
    return hidden


def protect_counts(counts, threshold=SMALL_CELL_THRESHOLD):
    """Protect a list of (label, count) that adds up to a printed total."""
    hidden = cells_to_hide(
        [(label, count, is_small(count, threshold)) for label, count in counts],
        threshold,
    )
    return [
        (label, count if label not in hidden
         else f"< {threshold}" if is_small(count, threshold)
         else suppressed())
        for label, count in counts
    ]


def percentage(part, whole):
    return f"{localize(round(part / whole * 100, 1))}%"


def protect_share(part, whole, threshold=SMALL_CELL_THRESHOLD):
    """Return (count, percentage) as text for "``part`` of ``whole`` people".

    When fewer than five people are in the part, or fewer than five are left
    out of it, only a limit is given.
    """
    if not whole:
        return "0", "—"
    if is_small(part, threshold):
        return f"< {threshold}", f"< {math.ceil(threshold / whole * 100)}%"
    if is_small(whole - part, threshold):
        limit = max(whole - threshold, 0)
        return f"> {limit}", f"> {math.floor(limit / whole * 100)}%"
    return str(part), percentage(part, whole)
