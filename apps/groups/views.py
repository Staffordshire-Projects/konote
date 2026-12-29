"""Group views: list, detail, session logging, membership, reports."""
import csv
import io
from collections import OrderedDict
from datetime import date as dt_date, timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import models, transaction
from django.db.models import Count
from django.http import Http404, HttpResponse, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import get_language, gettext as _

from apps.admin_settings.models import FeatureToggle, TerminologyOverride
from apps.reports.csv_utils import sanitise_csv_row, sanitise_filename

from django.urls import reverse

from apps.auth_app.decorators import requires_permission, requires_permission_global
from apps.clients.models import ClientFile
from apps.clients.views import _get_accessible_clients, _get_user_program_ids, _strip_accents
from apps.programs.access import get_blocked_client_ids
from apps.programs.models import UserProgramRole
from konote.viewed_clients import record_shown

from .forms import (
    GroupForm,
    MembershipAddForm,
    NameListForm,
    SessionAttendanceForm,
    SessionLogForm,
)
from .name_list import add_rows, match_rows
from .models import (
    Group,
    GroupMembership,
    GroupSession,
    GroupSessionAttendance,
    GroupSessionHighlight,
)


# ---------------------------------------------------------------------------
# Helper functions for program_role_required decorator
# ---------------------------------------------------------------------------


def _visible_memberships(group, user, **filters):
    """Group members, leaving out any client this user is blocked from."""
    return list(
        GroupMembership.objects.filter(group=group, **filters)
        .exclude(client_file_id__isnull=False, client_file_id__in=get_blocked_client_ids(user))
        .select_related("client_file")
    )


def _get_program_from_group(request, group_id, **kwargs):
    """Extract program from group_id in URL kwargs."""
    return get_object_or_404(Group, pk=group_id).program


def _get_program_from_session(request, session_id, **kwargs):
    """Extract program from session_id in URL kwargs."""
    return get_object_or_404(GroupSession, pk=session_id).group.program


def _get_program_from_group_or_related(request, group_id=None, membership_id=None, **kwargs):
    """Extract program from group_id or membership_id in URL kwargs."""
    if group_id:
        return get_object_or_404(Group, pk=group_id).program
    if membership_id:
        membership = get_object_or_404(GroupMembership, pk=membership_id)
        return membership.group.program
    raise ValueError("No group_id or membership_id in URL kwargs")


def _get_user_role_for_group(request, group):
    """Return the display name of the user's role in the group's program.

    Uses request-level caching so repeated calls in the same request
    don't issue extra DB queries.
    """
    if not group.program_id:
        return None
    if not hasattr(request, "_user_role_cache"):
        roles = UserProgramRole.objects.filter(
            user=request.user, status="active",
        ).only("program_id", "role")
        request._user_role_cache = {r.program_id: r for r in roles}
    role_obj = request._user_role_cache.get(group.program_id)
    return role_obj.get_role_display() if role_obj else None


def _get_request_terms(request):
    """Return terminology overrides for the current request language."""
    if hasattr(request, "_group_ui_terms_cache"):
        return request._group_ui_terms_cache

    lang = get_language() or "en"
    lang_prefix = "fr" if lang.startswith("fr") else "en"
    request._group_ui_terms_cache = TerminologyOverride.get_all_terms(lang=lang_prefix)
    return request._group_ui_terms_cache


def _get_group_label(request, plural=False):
    """Return the configured group/template label for this request."""
    key = "group_plural" if plural else "group"
    default = "Groups" if plural else "Group"
    return _get_request_terms(request).get(key, default)


def _build_group_breadcrumbs(request, group, leaf_label, attendance_context=False):
    """Build breadcrumbs for group and attendance screens."""
    breadcrumbs = []

    if attendance_context:
        breadcrumbs.append({
            "url": reverse("groups:attendance_hub"),
            "label": _("Attendance"),
        })
    else:
        breadcrumbs.append({
            "url": reverse("groups:group_list"),
            "label": _get_group_label(request, plural=True),
        })

    breadcrumbs.append({
        "url": reverse("groups:group_detail", args=[group.pk]),
        "label": group.name,
    })
    breadcrumbs.append({"url": "", "label": leaf_label})
    return breadcrumbs


# ---------------------------------------------------------------------------
# 1. Group list
# ---------------------------------------------------------------------------

@login_required
@requires_permission_global("group.view_roster")
def group_list(request):
    """List active groups the user has program access to."""
    user_program_ids = _get_user_program_ids(request.user)
    groups = Group.objects.filter(
        status="active",
        program_id__in=user_program_ids,
        program__service_model__in=["group", "both"],
    ).select_related("program")
    return render(request, "groups/group_list.html", {
        "groups": groups,
        "active_groups": groups,
    })


@login_required
@requires_permission_global("group.view_roster")
def attendance_hub(request):
    """Attendance landing page. Available whenever groups are switched on."""
    if not FeatureToggle.get_all_flags().get("groups", False):
        raise Http404

    user_program_ids = _get_user_program_ids(request.user)
    groups = (
        Group.objects.filter(
            status="active",
            program_id__in=user_program_ids,
            program__service_model__in=["group", "both"],
        )
        .select_related("program")
        .annotate(
            active_member_count=Count(
                "memberships",
                filter=models.Q(memberships__status="active"),
            )
        )
    )
    return render(request, "groups/attendance_hub.html", {
        "groups": groups,
        "breadcrumbs": [{"url": "", "label": _("Attendance")}],
        "nav_active": "attendance",
    })


# ---------------------------------------------------------------------------
# 2. Group detail
# ---------------------------------------------------------------------------

@login_required
@requires_permission("group.view_detail", _get_program_from_group)
def group_detail(request, group_id):
    """Detail view: roster and recent sessions."""
    group = get_object_or_404(Group, pk=group_id)

    # Block access if user has no role in the group's program
    user_program_ids = _get_user_program_ids(request.user)
    if group.program_id not in user_program_ids:
        return HttpResponseForbidden(_("You do not have access to this %(group_label)s.") % {
            "group_label": _get_group_label(request).lower(),
        })

    # Active members
    memberships = _visible_memberships(group, request.user, status="active")


    # Recent 10 sessions with present/total counts for session cards
    sessions = (
        GroupSession.objects.filter(group=group)
        .annotate(
            total_count=Count("attendance_records"),
            present_count=Count(
                "attendance_records",
                filter=models.Q(attendance_records__present=True),
            ),
        )
        .order_by("-session_date", "-pk")[:10]
    )

    context = {
        "group": group,
        "memberships": memberships,
        "sessions": sessions,
        "breadcrumbs": [
            {"url": reverse("groups:group_list"), "label": _get_group_label(request, plural=True)},
            {"url": "", "label": group.name},
        ],
        "user_role_for_program": _get_user_role_for_group(request, group),
    }

    return render(request, "groups/group_detail.html", context)


# ---------------------------------------------------------------------------
# 3. Group create
# ---------------------------------------------------------------------------

@login_required
@requires_permission_global("group.create")
def group_create(request):
    """Create a new group."""
    user_program_ids = _get_user_program_ids(request.user)
    if request.method == "POST":
        form = GroupForm(request.POST, user_program_ids=user_program_ids)
        if form.is_valid():
            group = form.save()
            messages.success(request, _("%(group_label)s created.") % {
                "group_label": _get_group_label(request),
            })
            return redirect("groups:group_detail", group_id=group.pk)
    else:
        form = GroupForm(user_program_ids=user_program_ids)
    return render(request, "groups/group_form.html", {
        "form": form,
        "editing": False,
    })


# ---------------------------------------------------------------------------
# 4. Group edit
# ---------------------------------------------------------------------------

@login_required
@requires_permission("group.edit", _get_program_from_group)
def group_edit(request, group_id):
    """Edit an existing group."""
    group = get_object_or_404(Group, pk=group_id)
    user_program_ids = _get_user_program_ids(request.user)
    if group.program_id not in user_program_ids:
        return HttpResponseForbidden(_("You do not have access to this %(group_label)s.") % {
            "group_label": _get_group_label(request).lower(),
        })
    if request.method == "POST":
        form = GroupForm(request.POST, instance=group, user_program_ids=user_program_ids)
        if form.is_valid():
            form.save()
            messages.success(request, _("%(group_label)s updated.") % {
                "group_label": _get_group_label(request),
            })
            return redirect("groups:group_detail", group_id=group.pk)
    else:
        form = GroupForm(instance=group, user_program_ids=user_program_ids)
    return render(request, "groups/group_form.html", {
        "form": form,
        "editing": True,
        "group": group,
    })


# ---------------------------------------------------------------------------
# 5. Session log -- THE CRITICAL 60-SECOND WORKFLOW
# ---------------------------------------------------------------------------

@login_required
@requires_permission("group.log_session", _get_program_from_group)
def session_log(request, group_id):
    """Log a group session with attendance and optional highlights.

    All active members are pre-checked (Rec #9) -- the facilitator unchecks
    anyone who was absent rather than checking everyone present.
    """
    group = get_object_or_404(Group, pk=group_id)
    user_program_ids = _get_user_program_ids(request.user)
    if group.program_id not in user_program_ids:
        return HttpResponseForbidden(_("You do not have access to this %(group_label)s.") % {
            "group_label": _get_group_label(request).lower(),
        })
    return _session_form(request, group)


@login_required
@requires_permission("group.log_session", _get_program_from_session)
def session_edit(request, session_id):
    """Correct a saved session: its date, notes or attendance."""
    session = get_object_or_404(GroupSession.objects.select_related("group"), pk=session_id)
    if session.group.program_id not in _get_user_program_ids(request.user):
        return HttpResponseForbidden(_("You do not have access to this %(group_label)s.") % {
            "group_label": _get_group_label(request).lower(),
        })
    return _session_form(request, session.group, session)


@login_required
@requires_permission("group.log_session", _get_program_from_session)
def session_delete(request, session_id):
    """Remove a session saved by mistake, with its attendance."""
    session = get_object_or_404(GroupSession.objects.select_related("group"), pk=session_id)
    group = session.group
    if group.program_id not in _get_user_program_ids(request.user):
        return HttpResponseForbidden(_("You do not have access to this %(group_label)s.") % {
            "group_label": _get_group_label(request).lower(),
        })
    if request.method == "POST":
        _record_session_change(request, session, "delete")
        session.delete()
        messages.success(request, _("Session deleted."))
        return redirect("groups:group_detail", group_id=group.pk)
    return render(request, "groups/session_delete.html", {
        "session": session,
        "group": group,
        "breadcrumbs": _build_group_breadcrumbs(
            request, group, _("Delete Session"), attendance_context=True),
    })


def _record_session_change(request, session, action, previous=None):
    """Keep the attendance as it was in the activity log, without names."""
    from apps.audit.models import AuditLog
    from konote.utils import get_client_ip

    AuditLog.objects.using("audit").create(
        event_timestamp=timezone.now(),
        user_id=request.user.pk,
        user_display=request.user.display_name,
        ip_address=get_client_ip(request),
        action=action,
        resource_type="group_session",
        resource_id=session.pk,
        program_id=session.group.program_id,
        is_demo_context=request.user.is_demo,
        old_values=previous or _session_values(session),
        new_values=_session_values(session) if action == "update" else {},
    )


def _session_values(session):
    records = session.attendance_records.filter(present=True).order_by("membership_id")
    return {
        "session_date": str(session.session_date),
        "present_membership_ids": list(records.values_list("membership_id", flat=True)),
    }


def _session_form(request, group, session=None):
    """Show and save the attendance sheet for a new or a saved session.

    On a new sheet everyone is ticked: the worker unticks whoever was absent.
    """
    members = _visible_memberships(group, request.user)
    attended, highlights = {}, {}
    if session:
        attended = dict(session.attendance_records.values_list("membership_id", "present"))
        highlights = {h.membership_id: h for h in session.highlights.all()}
        # Someone who joined later was not at this session, but can be ticked.
        members = [m for m in members if m.status == "active" or m.pk in attended]
    else:
        members = [m for m in members if m.status == "active"]
    members.sort(key=lambda member: _strip_accents(member.display_name).casefold())

    if request.method == "POST":
        form = SessionLogForm(request.POST, group=group, session=session)
        attendance_form = SessionAttendanceForm(request.POST, members=members)
        if form.is_valid() and attendance_form.is_valid():
            previous = _session_values(session) if session else None
            with transaction.atomic():
                saved = session or GroupSession(group=group, facilitator=request.user)
                saved.session_date = form.cleaned_data["session_date"]
                saved.group_vibe = form.cleaned_data["group_vibe"]
                saved.notes = form.cleaned_data["notes"]
                saved.save()
                for member, present, text in attendance_form.get_attendance_data():
                    # Do not mark a later member absent from an old session.
                    if present or member.pk in attended or not session:
                        GroupSessionAttendance.objects.update_or_create(
                            group_session=saved, membership=member,
                            defaults={"present": present},
                        )
                    highlight = highlights.get(member.pk)
                    if text:
                        highlight = highlight or GroupSessionHighlight(
                            group_session=saved, membership=member)
                        highlight.notes = text
                        highlight.save()
                    elif highlight:
                        highlight.delete()
            if session:
                _record_session_change(request, saved, "update", previous)
            messages.success(
                request, _("Session corrected.") if session else _("Session logged."))
            return redirect("groups:group_detail", group_id=group.pk)
    elif session:
        form = SessionLogForm(group=group, session=session, initial={
            "session_date": session.session_date,
            "group_vibe": session.group_vibe,
            "notes": session.notes,
        })
        attendance_form = SessionAttendanceForm(members=members, initial={
            **{f"present_{m.pk}": attended.get(m.pk, False) for m in members},
            **{f"highlight_{pk}": h.notes for pk, h in highlights.items()},
        })
    else:
        form = SessionLogForm(group=group, initial={"session_date": timezone.localdate()})
        attendance_form = SessionAttendanceForm(
            members=members, initial={f"present_{m.pk}": True for m in members})

    record_shown(m.client_file_id for m in members)
    return render(request, "groups/session_log.html", {
        "group": group,
        "session": session,
        "form": form,
        "attendance_rows": attendance_form.rows(),
        "has_highlights": bool(highlights),
        "breadcrumbs": _build_group_breadcrumbs(
            request,
            group,
            _("Correct Session") if session else _("Log Session"),
            attendance_context=True,
        ),
        "user_role_for_program": _get_user_role_for_group(request, group),
    })


# ---------------------------------------------------------------------------
# 6. Membership add
# ---------------------------------------------------------------------------

@login_required
@requires_permission("group.manage_members", _get_program_from_group)
def membership_add(request, group_id):
    """Add a member to a group (existing client or named non-client)."""
    group = get_object_or_404(Group, pk=group_id)
    user_program_ids = _get_user_program_ids(request.user)
    if group.program_id not in user_program_ids:
        return HttpResponseForbidden(_("You do not have access to this %(group_label)s.") % {
            "group_label": _get_group_label(request).lower(),
        })

    if request.method == "POST":
        form = MembershipAddForm(request.POST)
        if form.is_valid():
            client_file_id = form.cleaned_data["client_file"]
            member_name = form.cleaned_data["member_name"]
            role = form.cleaned_data["role"]

            if client_file_id:
                # Security: only allow adding clients the user can see
                client = get_object_or_404(
                    _get_accessible_clients(request.user), pk=client_file_id,
                )
                # Check for duplicate membership
                if GroupMembership.objects.filter(
                    group=group, client_file=client, status="active",
                ).exists():
                    messages.warning(request, _("This participant is already a member."))
                else:
                    GroupMembership.objects.create(
                        group=group,
                        client_file=client,
                        role=role,
                    )
                    messages.success(request, _("Member added."))
            else:
                GroupMembership.objects.create(
                    group=group,
                    member_name=member_name,
                    role=role,
                )
                messages.success(request, _("Member added."))

            return redirect("groups:group_detail", group_id=group.pk)
        else:
            # Form validation failed -- show errors via messages
            for error in form.non_field_errors():
                messages.error(request, error)
            return redirect("groups:group_detail", group_id=group.pk)

    # GET -- show the add-member form
    clients = _get_accessible_clients(request.user).filter(status="active").order_by("pk")
    return render(request, "groups/membership_add.html", {
        "group": group,
        "clients": clients,
        "breadcrumbs": [
            {"url": reverse("groups:group_list"), "label": _get_group_label(request, plural=True)},
            {"url": reverse("groups:group_detail", args=[group.pk]), "label": group.name},
            {"url": "", "label": _("Add Member")},
        ],
    })


@login_required
@requires_permission("group.manage_members", _get_program_from_group)
@requires_permission("client.create", _get_program_from_group)
def membership_paste(request, group_id):
    """Add many people at once: paste a list, check it, then confirm."""
    group = get_object_or_404(Group, pk=group_id)
    if group.program_id not in _get_user_program_ids(request.user):
        return HttpResponseForbidden(_("You do not have access to this %(group_label)s.") % {
            "group_label": _get_group_label(request).lower(),
        })

    form = NameListForm(request.POST or None)
    rows = []
    if request.method == "POST" and form.is_valid():
        rows = match_rows(form.rows, group, _get_accessible_clients(request.user))
        if "confirm" in request.POST and not any(row.problem for row in rows):
            created, added = add_rows(rows, group, request.user)
            messages.success(request, _(
                "%(added)d people added. %(created)d new files created."
            ) % {"added": added, "created": created})
            return redirect("groups:group_detail", group_id=group.pk)
        record_shown([row.client.pk for row in rows if row.client])

    return render(request, "groups/membership_paste.html", {
        "group": group,
        "form": form,
        "rows": rows,
        "problem_count": sum(1 for row in rows if row.problem),
        "to_add": sum(1 for row in rows if not row.problem and row.status in ("new", "existing")),
        "breadcrumbs": [
            {"url": reverse("groups:group_list"), "label": _get_group_label(request, plural=True)},
            {"url": reverse("groups:group_detail", args=[group.pk]), "label": group.name},
            {"url": "", "label": _("Paste a list of names")},
        ],
    })


# ---------------------------------------------------------------------------
# 7. Membership remove
# ---------------------------------------------------------------------------

@login_required
@requires_permission("group.manage_members", _get_program_from_group_or_related)
def membership_remove(request, membership_id):
    """Deactivate a membership (POST only)."""
    membership = get_object_or_404(GroupMembership, pk=membership_id)
    user_program_ids = _get_user_program_ids(request.user)
    if membership.group.program_id not in user_program_ids:
        return HttpResponseForbidden(_("You do not have access to this %(group_label)s.") % {
            "group_label": _get_group_label(request).lower(),
        })
    if request.method == "POST":
        membership.status = "inactive"
        membership.save()
        messages.success(request, _("Member removed."))
    return redirect("groups:group_detail", group_id=membership.group_id)


# ---------------------------------------------------------------------------
# 11. Attendance report
# ---------------------------------------------------------------------------

@login_required
@requires_permission("group.view_report", _get_program_from_group)
def attendance_report(request, group_id):
    """Attendance report: member x session matrix with CSV export.

    Shows attendance for a date range (default: last 3 months).
    Sortable by attendance rate so staff can see who's been missing.
    CSV export for program reporting.
    """
    group = get_object_or_404(Group, pk=group_id)
    user_program_ids = _get_user_program_ids(request.user)
    if group.program_id not in user_program_ids:
        return HttpResponseForbidden(_("You do not have access to this %(group_label)s.") % {
            "group_label": _get_group_label(request).lower(),
        })

    # Date range (default: last 3 months)
    today = timezone.localdate()
    default_from = today - timedelta(days=90)
    date_from = request.GET.get("date_from", "")
    date_to = request.GET.get("date_to", "")

    try:
        date_from_parsed = dt_date.fromisoformat(date_from) if date_from else default_from
    except ValueError:
        date_from_parsed = default_from

    try:
        date_to_parsed = dt_date.fromisoformat(date_to) if date_to else today
    except ValueError:
        date_to_parsed = today

    # Get sessions in range
    sessions = (
        GroupSession.objects.filter(
            group=group,
            session_date__gte=date_from_parsed,
            session_date__lte=date_to_parsed,
        )
        .order_by("session_date")
    )

    # All active + any historically-attending members
    all_memberships = _visible_memberships(group, request.user)

    # Get all attendance records for these sessions
    attendance_qs = (
        GroupSessionAttendance.objects.filter(
            group_session__in=sessions,
            membership__in=[m.pk for m in all_memberships],
        )
        .select_related("membership", "membership__client_file", "group_session")
    )

    # Build the matrix: {membership_id: {session_id: present_bool}}
    # Also track member info and totals
    members_data = OrderedDict()  # {membership_id: {"name": str, "sessions": {}, "present": 0, "total": 0}}
    session_list = list(sessions)

    # Initialise from all active + any historically-attending members

    for m in all_memberships:
        members_data[m.pk] = {
            "name": m.display_name,
            "sessions": {},
            "present": 0,
            "total": 0,
        }

    record_shown(m.client_file_id for m in all_memberships)

    # Fill in attendance data
    for att in attendance_qs:
        mid = att.membership_id
        if mid not in members_data:
            members_data[mid] = {
                "name": att.membership.display_name,
                "sessions": {},
                "present": 0,
                "total": 0,
            }
        members_data[mid]["sessions"][att.group_session_id] = att.present
        members_data[mid]["total"] += 1
        if att.present:
            members_data[mid]["present"] += 1

    # Calculate attendance rates and sort by rate (ascending = most absent first)
    for mid, data in members_data.items():
        if data["total"] > 0:
            data["rate"] = round(data["present"] / data["total"] * 100)
        else:
            data["rate"] = None  # No sessions in range

    # Sort: members with attendance data first (by rate ascending), then members with no data
    sorted_members = sorted(
        members_data.items(),
        key=lambda x: (x[1]["rate"] is None, x[1]["rate"] if x[1]["rate"] is not None else 0),
    )

    # Build rows for template/CSV
    rows = []
    for mid, data in sorted_members:
        row_sessions = []
        for s in session_list:
            present = data["sessions"].get(s.pk)
            row_sessions.append(present)  # True, False, or None (not recorded)
        rows.append({
            "name": data["name"],
            "sessions": row_sessions,
            "present": data["present"],
            "total": data["total"],
            "rate": data["rate"],
        })

    # CSV export
    if request.GET.get("format") == "csv":
        csv_buffer = io.StringIO()
        writer = csv.writer(csv_buffer)

        # Header comment rows
        writer.writerow(sanitise_csv_row(
            [f"# {_('Attendance Report')}: {group.name}"]
        ))
        writer.writerow(sanitise_csv_row(
            [f"# {_('Date range')}: {date_from_parsed} — {date_to_parsed}"]
        ))
        writer.writerow(sanitise_csv_row(
            [f"# {_('Total sessions')}: {len(session_list)}"]
        ))
        writer.writerow([])

        # Column headers
        header = [_("Member")]
        for s in session_list:
            header.append(str(s.session_date))
        header.extend([_("Present"), _("Total"), _("Rate %")])
        writer.writerow(sanitise_csv_row(header))

        # Data rows
        for row in rows:
            csv_row = [row["name"]]
            for present in row["sessions"]:
                if present is True:
                    csv_row.append(_("Yes"))
                elif present is False:
                    csv_row.append(_("No"))
                else:
                    csv_row.append("—")
            csv_row.extend([
                row["present"],
                row["total"],
                f"{row['rate']}%" if row["rate"] is not None else "—",
            ])
            writer.writerow(sanitise_csv_row(csv_row))

        content = csv_buffer.getvalue()
        safe_name = sanitise_filename(group.name.replace(" ", "_"))
        filename = f"attendance_{safe_name}_{date_from_parsed}_{date_to_parsed}.csv"
        response = HttpResponse(content, content_type="text/csv")
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        return response

    return render(request, "groups/attendance_report.html", {
        "group": group,
        "sessions": session_list,
        "rows": rows,
        "date_from": str(date_from_parsed),
        "date_to": str(date_to_parsed),
        "total_sessions": len(session_list),
        "breadcrumbs": _build_group_breadcrumbs(
            request,
            group,
            _("Attendance Report"),
            attendance_context=True,
        ),
    })
