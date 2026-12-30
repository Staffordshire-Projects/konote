"""Matching programs, metrics and goals to published code lists.

The lists come from the Common Impact Data Standard (CIDS), published by
Common Approach. A suggestion stays a draft until a person approves it, and
only approved codes are printed in reports.
"""
import csv
import io
import logging
import math
import re
from collections import Counter

import requests
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.admin_settings.models import CidsCodeList, TaxonomyMapping, get_access_tier
from apps.auth_app.constants import ROLE_PROGRAM_MANAGER

logger = logging.getLogger(__name__)

SOURCE = "https://codelist.commonapproach.org"
DOWNLOAD_TIMEOUT = 20

# list name: (label, publisher)
CODE_LISTS = {
    "SDGImpacts": (_("UN Sustainable Development Goals"), "United Nations"),
    "IRISImpactTheme": (_("IRIS+ impact themes"), "GIIN"),
    "IRISImpactCategory": (_("IRIS+ impact categories"), "GIIN"),
    "IrisMetric53": (_("IRIS+ metrics"), "GIIN"),
    "ICNPOsector": (_("Nonprofit sectors (ICNPO)"), "United Nations"),
    "PopulationServed": (_("Populations served"), "Common Approach"),
}

PROGRAM, METRIC, GOAL = "program", "metric", "goal"

# Lists that make sense for each kind of item. The first one is shown first.
LISTS_FOR = {
    PROGRAM: ["ICNPOsector", "PopulationServed", "SDGImpacts", "IRISImpactTheme"],
    METRIC: ["IrisMetric53", "SDGImpacts", "IRISImpactTheme"],
    GOAL: ["SDGImpacts", "IRISImpactTheme", "IRISImpactCategory"],
}

FIELD_FOR = {PROGRAM: "program", METRIC: "metric_definition", GOAL: "plan_target"}


# ── The code lists ──────────────────────────────────────────────────


def _download(list_name):
    response = requests.get(f"{SOURCE}/{list_name}.csv", timeout=DOWNLOAD_TIMEOUT)
    response.raise_for_status()
    entries = {}
    for row in csv.DictReader(io.StringIO(response.content.decode("utf-8-sig"))):
        code, label = (row.get("CODE") or "").strip(), (row.get("LABEL_EN") or "").strip()
        if code and label:
            entries[code] = CidsCodeList(
                list_name=list_name,
                code=code[:100],
                label=label[:255],
                description=(row.get("DESCRIPTION_EN") or "").strip(),
                specification_uri=f"{SOURCE}/codeLists/{list_name}",
                defined_by_name=CODE_LISTS[list_name][1],
                source_url=(row.get("URL") or "").strip()[:200],
                version_date=timezone.localdate(),
            )
    if not entries:
        raise ValueError("no codes in the file")
    return list(entries.values())


def load_code_lists():
    """Get every code list again. Return the names of the lists that failed.

    A list that fails keeps the codes it had. Approved codes keep their own
    copy of the code and label, so replacing a list never changes them.
    """
    failed = []
    for list_name in CODE_LISTS:
        try:
            entries = _download(list_name)
        except (requests.RequestException, ValueError, csv.Error) as exc:
            logger.warning("Could not load code list %s: %s", list_name, exc)
            failed.append(list_name)
            continue
        with transaction.atomic():
            CidsCodeList.objects.filter(list_name=list_name).delete()
            CidsCodeList.objects.bulk_create(entries)
    return failed


def entries_for(list_name):
    entries = list(CidsCodeList.objects.filter(list_name=list_name))
    return sorted(entries, key=lambda e: (int(e.code) if e.code.isdigit() else 0, e.label))


# ── Who may match what ──────────────────────────────────────────────


def _managed_program_ids(user):
    from apps.programs.models import UserProgramRole

    return set(
        UserProgramRole.objects.filter(
            user=user, role=ROLE_PROGRAM_MANAGER, status="active",
        ).values_list("program_id", flat=True)
    )


def goal_program_ids(user, active_program_ids=None):
    """Programs whose goals this user may match: their own, as a manager.

    Being an administrator gives no access to goals. With clinical safeguards
    on (tier 3), the manager also needs a current access grant for the program.
    """
    ids = _managed_program_ids(user)
    if active_program_ids:
        ids &= set(active_program_ids)
    if get_access_tier() >= 3:
        from apps.auth_app.models import AccessGrant

        ids &= set(
            AccessGrant.objects.filter(
                user=user, is_active=True, expires_at__gt=timezone.now(),
                client_file__isnull=True,
            ).values_list("program_id", flat=True)
        )
    return ids


def items_for(kind, user, active_program_ids=None):
    """Return the programs, metrics or goals this user may match to codes."""
    from apps.plans.models import MetricDefinition, PlanTarget
    from apps.programs.models import Program

    if kind == PROGRAM:
        programs = Program.objects.filter(status="active").order_by("name")
        return programs if user.is_admin else programs.filter(pk__in=_managed_program_ids(user))

    if kind == METRIC:
        metrics = MetricDefinition.objects.filter(
            status="active", is_enabled=True).order_by("name", "pk")
        if user.is_admin:
            return metrics
        return metrics.filter(owning_program_id__in=_managed_program_ids(user))

    from apps.clients.models import ClientProgramEnrolment, ServiceEpisode
    from apps.programs.access import get_blocked_client_ids

    program_ids = goal_program_ids(user, active_program_ids)
    return PlanTarget.objects.filter(
        plan_section__program_id__in=program_ids,
        status__in=PlanTarget.ACTIVE_STATUSES,
        client_file__is_demo=user.is_demo,
        client_file_id__in=ClientProgramEnrolment.objects.filter(
            program_id__in=program_ids, status__in=ServiceEpisode.ACCESSIBLE_STATUSES,
        ).values("client_file_id"),
    ).exclude(
        client_file_id__in=get_blocked_client_ids(user),
    ).select_related("client_file", "plan_section__program").order_by("-pk")


def describe(kind, item):
    """Return the words used to match an item to a code."""
    if kind == PROGRAM:
        parts = [item.name, item.description]
    elif kind == METRIC:
        parts = [item.name, item.definition]
    else:
        parts = [item.name, item.description, item.client_goal]
    return "\n".join(part for part in parts if part)


# ── Suggestions ─────────────────────────────────────────────────────

_COMMON_WORDS = frozenset(
    "about access after also been being client clients each from goal goals good have help "
    "into more most number other participant participants people person program programs "
    "that their them they this through want wants week with within work would".split()
)


def _stems(text):
    """Return the longer words of a text, cut so "housing" matches "house"."""
    words = re.findall(r"[^\W\d_]{4,}", str(text or "").lower())
    return {
        re.sub(r"(ing|ed|es|s|e)$", "", word)[:5] for word in words if word not in _COMMON_WORDS
    }


def match_by_words(texts, entries, limit=2):
    """Suggest codes that share words with each text. Nothing is sent anywhere.

    ``texts`` is {item id: text}. Returns {item id: [(code, reason)]}. An item
    that shares no word with any label gets no suggestion.
    """
    labels = {e.code: _stems(e.label) for e in entries}
    details = {e.code: _stems(e.description) for e in entries}
    seen = Counter(stem for code in labels for stem in labels[code] | details[code])
    found = {}
    for item_id, text in texts.items():
        stems = _stems(text)
        scores = []
        for code, label in labels.items():
            in_label = stems & label
            if not in_label:
                continue
            weight = sum(math.log(1 + len(entries) / seen[s]) for s in in_label)
            extra = sum(math.log(1 + len(entries) / seen[s])
                        for s in (stems & details[code]) - in_label)
            scores.append((weight / math.sqrt(len(label)) + extra / 4, code))
        scores.sort(key=lambda pair: (-pair[0], pair[1]))
        found[item_id] = [(code, "") for _score, code in scores[:limit]]
    return found


def _can_go_to_openrouter(metric):
    """A scale drafted from someone's own words can describe that person."""
    from apps.plans.views import GOAL_DRAFT_AUTHOR

    return not any(
        entry.get("author") == GOAL_DRAFT_AUTHOR for entry in metric.rationale_log or []
    )


def ai_allowed(kind):
    """Return True if an AI service may be asked about this kind of item."""
    from konote.ai_views import _ai_participant_data_enabled, _ai_tools_enabled

    return _ai_participant_data_enabled() if kind == GOAL else _ai_tools_enabled()


def _texts_for_ai(kind, items):
    if kind == GOAL:
        from apps.reports.pii_scrub import scrub_pii
        from konote.ai_views import _client_names, _name_parts, get_program_known_names

        names = {}
        texts = {}
        for goal in items:
            program = goal.plan_section.program
            if program.pk not in names:
                names[program.pk] = get_program_known_names(program)
            known = names[program.pk] | _name_parts(_client_names(goal.client_file))
            texts[goal.pk] = scrub_pii(describe(kind, goal), known)
        return texts
    return {
        item.pk: describe(kind, item) for item in items
        if kind != METRIC or _can_go_to_openrouter(item)
    }


def suggest(request, kind, items, list_name):
    """Save draft codes for items that have none. Return (drafts made, AI used).

    AI is asked only where the agency allows it. Otherwise, or if it does not
    answer, codes are suggested by matching words on this server.
    """
    from konote import ai
    from konote.ai_views import log_ai_use

    field = FIELD_FOR[kind]
    earlier = TaxonomyMapping.objects.filter(
        taxonomy_list_name=list_name, **{f"{field}__in": [item.pk for item in items]},
    ).values_list(f"{field}_id", "taxonomy_code", "mapping_status")
    has_code = {pk for pk, _code, status in earlier if status in ("draft", "approved")}
    refused = {(pk, code) for pk, code, status in earlier if status == "rejected"}
    items = [item for item in items if item.pk not in has_code]
    entries = entries_for(list_name)
    if not items or not entries:
        return 0, False

    answers = None
    if ai_allowed(kind):
        texts = _texts_for_ai(kind, items)
        if texts:
            if kind == GOAL:
                for program in {goal.plan_section.program for goal in items}:
                    log_ai_use(request, "standard_codes", program=program, items=sum(
                        goal.plan_section.program_id == program.pk for goal in items))
            answers = ai.suggest_codes(
                texts, [(e.code, e.label, e.description) for e in entries],
                participant_text=kind == GOAL,
            )
    used_ai = answers is not None
    answers = answers or {}
    by_words = match_by_words(
        {item.pk: describe(kind, item) for item in items if item.pk not in answers}, entries)

    labels = {e.code: e.label for e in entries}
    drafts = []
    for item in items:
        from_ai = item.pk in answers
        for code, reason in answers.get(item.pk) or by_words.get(item.pk, []):
            if code not in labels or (item.pk, code) in refused:
                continue
            drafts.append(TaxonomyMapping(
                **{field: item},
                taxonomy_system=system_for(list_name),
                taxonomy_list_name=list_name,
                taxonomy_code=code,
                taxonomy_label=labels[code],
                mapping_status="draft",
                mapping_source="ai_suggested" if from_ai else "system_suggested",
                # The reason can repeat the person's words, and is not encrypted
                rationale="" if kind == GOAL else reason,
            ))
    TaxonomyMapping.objects.bulk_create(drafts)
    return len(drafts), used_ai


def system_for(list_name):
    if list_name == "SDGImpacts":
        return "sdg"
    return "iris_plus" if list_name.lower().startswith("iris") else "common_approach"


def set_status(mapping, status, user):
    mapping.mapping_status = status
    mapping.reviewed_by = user
    mapping.reviewed_at = timezone.now()
    mapping.save(update_fields=["mapping_status", "reviewed_by", "reviewed_at"])


def add_code(kind, item, entry, user):
    """Approve a code that a person picked from the list."""
    field = FIELD_FOR[kind]
    mapping = TaxonomyMapping.objects.filter(
        taxonomy_list_name=entry.list_name, taxonomy_code=entry.code, **{field: item},
    ).first() or TaxonomyMapping(
        taxonomy_system=system_for(entry.list_name), taxonomy_list_name=entry.list_name,
        taxonomy_code=entry.code, **{field: item},
    )
    mapping.taxonomy_label = entry.label
    mapping.mapping_source = "manual"
    mapping.rationale = ""
    mapping.mapping_status = "approved"
    mapping.reviewed_by = user
    mapping.reviewed_at = timezone.now()
    mapping.save()
    return mapping


# ── Approved codes, for reports and exports ─────────────────────────


def list_label(list_name):
    return str(CODE_LISTS[list_name][0]) if list_name in CODE_LISTS else list_name


def approved():
    return TaxonomyMapping.objects.filter(mapping_status="approved").order_by(
        "taxonomy_list_name", "taxonomy_label", "pk")


def report_codes(period, metrics, threshold):
    """Return the approved codes to print in a report about ``period``.

    Goals are printed as the number of people served who have a goal with
    that code. Small numbers are hidden, and a confidential program's goals
    are left out.
    """
    from apps.reports.suppression import suppress_small_cell

    rows = [
        {"item": item, "list": list_label(m.taxonomy_list_name),
         "code": m.taxonomy_code, "label": m.taxonomy_label}
        for field, things in (("program", period.programs), ("metric_definition", metrics))
        for m in approved().filter(**{f"{field}__in": things}).select_related(field)
        for item in [getattr(m, field).translated_name]
    ]
    people = {}
    if not period.confidential:
        for m in approved().filter(
            plan_target__plan_section__program__in=period.programs,
            plan_target__client_file_id__in=period.served_ids(),
        ).exclude(plan_target__status="deactivated").select_related("plan_target"):
            key = (m.taxonomy_list_name, m.taxonomy_code, m.taxonomy_label)
            people.setdefault(key, set()).add(m.plan_target.client_file_id)
    goals = [
        {"list": list_label(name), "code": code, "label": label,
         "people": suppress_small_cell(len(ids), threshold)}
        for (name, code, label), ids in people.items()
    ]
    return {"work": rows, "goals": goals} if rows or goals else None
