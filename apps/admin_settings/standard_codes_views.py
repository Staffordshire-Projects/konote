"""The Standard Codes page, for administrators and program managers.

Every view finds its item through ``items_for``, so nobody can match, approve
or see an item outside their own programs, or a goal of someone they are
blocked from.
"""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.http import Http404, HttpResponseForbidden, QueryDict
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import ngettext
from django.views.decorators.http import require_POST
from django_ratelimit.decorators import ratelimit

from apps.audit.models import AuditLog
from apps.auth_app.decorators import admin_required, demo_read_only, requires_permission
from konote.utils import get_client_ip
from konote.viewed_clients import record_shown

from . import standard_codes as codes
from .models import CidsCodeList, TaxonomyMapping
from .standard_codes_forms import CodeFilterForm, CodePickForm

# Small, because one AI request covers a whole page
PER_PAGE = 10


def _log(request, action, mapping_id, **metadata):
    AuditLog.objects.using("audit").create(
        event_timestamp=timezone.now(),
        user_id=request.user.pk,
        user_display=str(request.user),
        ip_address=get_client_ip(request),
        action=action,
        resource_type="standard_code",
        resource_id=mapping_id,
        metadata=metadata,
        is_demo_context=request.user.is_demo,
    )


def _filters(data):
    form = CodeFilterForm(data)
    if form.is_valid():
        return form.cleaned_data
    return {"kind": codes.PROGRAM, "list": codes.LISTS_FOR[codes.PROGRAM][0], "uncoded": False}


def _items(request, chosen):
    items = codes.items_for(
        chosen["kind"], request.user, getattr(request, "active_program_ids", None))
    if chosen["uncoded"]:
        items = items.exclude(pk__in=codes.approved().filter(
            taxonomy_list_name=chosen["list"],
            **{f"{codes.FIELD_FOR[chosen['kind']]}__isnull": False},
        ).values(f"{codes.FIELD_FOR[chosen['kind']]}_id"))
    return items


def _page(request, chosen):
    return Paginator(_items(request, chosen), PER_PAGE).get_page(request.POST.get("page") or request.GET.get("page"))


def _row(kind, item, mappings):
    row = {"item": item, "approved": [], "drafts": []}
    if kind == codes.GOAL:
        row.update(name=item.name, detail=item.description, quote=item.client_goal,
                   program=item.plan_section.program.translated_name)
    elif kind == codes.METRIC:
        row.update(name=item.translated_name, detail=item.definition)
    else:
        row.update(name=item.translated_name, detail=item.description)
    for mapping in mappings:
        row["approved" if mapping.mapping_status == "approved" else "drafts"].append(mapping)
    return row


def _back(chosen, page=1):
    query = QueryDict(mutable=True)
    query.update({"kind": chosen["kind"], "list": chosen["list"], "page": page})
    if chosen["uncoded"]:
        query["uncoded"] = "on"
    return f"{reverse('standard_codes:list')}?{query.urlencode()}"


@login_required
@requires_permission("metric.manage", allow_admin=True)
def code_list(request):
    """Programs, metrics or goals with their codes and suggestions."""
    chosen = _filters(request.GET)
    kind = chosen["kind"]
    field = codes.FIELD_FOR[kind]
    page = _page(request, chosen)
    items = list(page)
    if kind == codes.GOAL:
        record_shown(goal.client_file_id for goal in items)

    found = {}
    for mapping in TaxonomyMapping.objects.filter(
        taxonomy_list_name=chosen["list"], mapping_status__in=["draft", "approved"],
        **{f"{field}__in": [item.pk for item in items]},
    ):
        found.setdefault(getattr(mapping, f"{field}_id"), []).append(mapping)

    kinds = [(codes.PROGRAM, _("Programs")), (codes.METRIC, _("Metrics"))]
    if codes.goal_program_ids(request.user, getattr(request, "active_program_ids", None)):
        kinds.append((codes.GOAL, _("Goals")))
    loaded = CidsCodeList.objects.order_by("-version_date").first()
    return render(request, "admin_settings/standard_codes/list.html", {
        "chosen": chosen,
        "kinds": kinds,
        "lists": [(name, codes.list_label(name)) for name in codes.LISTS_FOR[kind]],
        "list_label": codes.list_label(chosen["list"]),
        "page": page,
        "rows": [_row(kind, item, found.get(item.pk, [])) for item in items],
        "entries": codes.entries_for(chosen["list"]),
        "loaded": loaded,
        "ai_allowed": codes.ai_allowed(kind),
        "is_goals": kind == codes.GOAL,
    })


@login_required
@admin_required
@demo_read_only
@require_POST
def load_lists(request):
    """Get the published code lists from Common Approach."""
    failed = codes.load_code_lists()
    _log(request, "update", 0, lists=[n for n in codes.CODE_LISTS if n not in failed], failed=failed)
    if failed:
        messages.error(request, _("These lists could not be loaded: %(lists)s. Try again later. If it keeps failing, ask whoever looks after the server whether it can reach codelist.commonapproach.org.") % {
            "lists": ", ".join(codes.list_label(name) for name in failed)})
    else:
        messages.success(request, _("The code lists are up to date."))
    return redirect("standard_codes:list")


@login_required
@requires_permission("metric.manage", allow_admin=True)
@require_POST
@ratelimit(key="user", rate="30/h", method="POST", block=False)
def suggest_codes(request):
    """Suggest codes for the items on one page that have none."""
    chosen = _filters(request.POST)
    page = _page(request, chosen)
    back = _back(chosen, page.number)
    if getattr(request, "limited", False):
        messages.error(request, _("Too many requests. Please wait a few minutes before trying again."))
        return redirect(back)

    may_ask_ai = codes.ai_allowed(chosen["kind"])
    made, used_ai = codes.suggest(request, chosen["kind"], list(page), chosen["list"])
    if made:
        messages.success(request, ngettext(
            "%(count)d code suggested. Check it before you approve it.",
            "%(count)d codes suggested. Check each one before you approve it.", made,
        ) % {"count": made})
    else:
        messages.info(request, _("No new suggestions. You can choose a code yourself."))
    if may_ask_ai and made and not used_ai:
        messages.warning(request, _("AI did not answer, so these come from matching words."))
    return redirect(back)


@login_required
@requires_permission("metric.manage", allow_admin=True)
@require_POST
def review_code(request, mapping_id):
    """Approve or dismiss a suggestion, or remove an approved code."""
    mapping = get_object_or_404(
        TaxonomyMapping, pk=mapping_id, mapping_status__in=["draft", "approved"])
    kind = next(k for k, f in codes.FIELD_FOR.items() if getattr(mapping, f"{f}_id"))
    item_id = getattr(mapping, f"{codes.FIELD_FOR[kind]}_id")
    if not codes.items_for(
        kind, request.user, getattr(request, "active_program_ids", None),
    ).filter(pk=item_id).exists():
        return HttpResponseForbidden(_("Access denied."))

    status = {"approve": "approved", "dismiss": "rejected"}.get(request.POST.get("action"))
    if status is None:
        raise Http404
    codes.set_status(mapping, status, request.user)
    _log(request, "update", mapping.pk, item=kind, item_id=item_id,
         code_list=mapping.taxonomy_list_name, status=status)
    chosen = _filters(request.POST)
    return redirect(f"{_back(chosen, request.POST.get('page') or 1)}#item-{item_id}")


@login_required
@requires_permission("metric.manage", allow_admin=True)
@require_POST
def pick_code(request, item_id):
    """Approve a code chosen by hand."""
    chosen = _filters(request.POST)
    item = get_object_or_404(codes.items_for(
        chosen["kind"], request.user, getattr(request, "active_program_ids", None)), pk=item_id)
    form = CodePickForm(request.POST, list_name=chosen["list"])
    if form.is_valid():
        mapping = codes.add_code(chosen["kind"], item, form.cleaned_data["code"], request.user)
        _log(request, "update", mapping.pk, item=chosen["kind"], item_id=item.pk,
             code_list=chosen["list"], status="approved")
    else:
        messages.error(request, _("That code is not in this list. Choose one from the list as you type."))
    return redirect(f"{_back(chosen, request.POST.get('page') or 1)}#item-{item.pk}")
