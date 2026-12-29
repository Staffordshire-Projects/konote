"""Root URL — staff dashboard with search, recent clients, and alerts."""
from datetime import timedelta

from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.urls import path
from django.utils import timezone

from apps.auth_app.constants import ROLE_EXECUTIVE, ROLE_PROGRAM_MANAGER, ROLE_RANK, ROLE_RECEPTIONIST
from apps.auth_app.decorators import _get_user_highest_role, _get_user_highest_role_any
from konote.viewed_clients import record_shown


@login_required
def home(request):
    from apps.admin_settings.models import InstanceSetting
    from apps.clients.models import ClientFile, ClientProgramEnrolment
    from apps.clients.views import _get_accessible_clients, _get_accessible_programs, get_client_queryset
    from apps.events.models import Alert
    from apps.groups.models import GroupSessionAttendance
    from apps.notes.models import NoteDraft, ProgressNote
    from apps.programs.access import get_blocked_client_ids, get_client_or_403, get_user_program_ids, in_programs
    from apps.programs.models import UserProgramRole

    # --- Admin-only users have no program roles and cannot see participants ---
    # Redirect them to the admin settings dashboard instead.
    has_program_roles = UserProgramRole.objects.filter(
        user=request.user, status="active"
    ).exists()
    if request.user.is_admin and not has_program_roles:
        from apps.admin_settings.start_views import start_available
        if start_available():
            return redirect("admin_settings:start")
        return redirect("admin_settings:dashboard")

    # --- Recently viewed clients (stored in session) ---
    # Security: only clients the user can still open (demo separation,
    # current program roles, access blocks)
    recent_ids = request.session.get("recent_clients", [])
    recent_clients = []
    if recent_ids:
        still_accessible = _get_accessible_clients(request.user)
        clients_by_id = {c.pk: c for c in still_accessible.filter(pk__in=recent_ids)}
        # Preserve order
        for cid in recent_ids:
            if cid in clients_by_id:
                c = clients_by_id[cid]
                recent_clients.append({
                    "client": c,
                    "name": f"{c.first_name} {c.last_name}",
                })

    # --- Check user role to determine if clinical data should be shown ---
    # BUG-12: Get user's highest role across all programs
    user_role = _get_user_highest_role(request.user)
    is_receptionist = user_role == ROLE_RECEPTIONIST

    # DASH-ROLES1: Detect PM and executive using the inclusive helper
    highest_role_any = _get_user_highest_role_any(request.user)
    is_executive = highest_role_any == ROLE_EXECUTIVE
    is_pm = highest_role_any == ROLE_PROGRAM_MANAGER and not is_executive

    # CONF9: Use active program context from middleware if available
    active_ids = getattr(request, "active_program_ids", None)
    accessible = _get_accessible_clients(request.user, active_program_ids=active_ids)

    # --- Clinical data (hidden from Front Desk and executive-only users) ---
    # Security: Front Desk should not see stats, alerts, notes, or follow-ups.
    # Executive-only users see de-identified aggregates instead (added in B3).
    if is_receptionist or is_executive:
        active_count = 0
        total_count = 0
        active_alerts = []
        alert_count = 0
        notes_today_count = 0
        pending_follow_ups = []
        follow_up_count = 0
        needs_attention = []
        needs_attention_count = 0
    else:
        # --- Quick stats ---
        active_count = accessible.filter(status="active").count()
        total_count = accessible.count()
        # Clinical staff sees full dashboard
        accessible_ids = list(accessible.values_list("pk", flat=True))

        # --- Active alerts (across all accessible clients) ---
        own_work = in_programs(get_user_program_ids(request.user, active_ids))
        active_alerts = Alert.objects.filter(
            own_work,
            client_file_id__in=accessible_ids,
            status="default",
        ).select_related("client_file").order_by("-created_at")[:5]
        alert_count = active_alerts.count()

        # --- Notes recorded today ---
        today_start = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)
        notes_today_count = ProgressNote.objects.filter(
            own_work,
            client_file_id__in=accessible_ids,
            created_at__gte=today_start,
        ).count()

        # --- Pending follow-ups for this user ---
        pending_follow_ups = ProgressNote.objects.filter(
            author=request.user,
            follow_up_date__lte=timezone.localdate(),
            follow_up_completed_at__isnull=True,
            status="default",
        ).exclude(
            client_file_id__in=get_blocked_client_ids(request.user),
        ).select_related("client_file").order_by("follow_up_date")
        follow_up_count = pending_follow_ups.count()
        pending_follow_ups = pending_follow_ups[:10]

        # --- Clients not seen in 30+ days ---
        thirty_days_ago = timezone.now() - timedelta(days=30)
        # Get clients with recent notes, or present at a recent group session
        clients_with_recent_notes = set(
            ProgressNote.objects.filter(
                client_file_id__in=accessible_ids,
                created_at__gte=thirty_days_ago,
            ).values_list("client_file_id", flat=True)
        )
        clients_with_recent_notes |= set(
            GroupSessionAttendance.objects.filter(
                present=True,
                membership__client_file_id__in=accessible_ids,
                group_session__session_date__gte=timezone.localdate(thirty_days_ago),
            ).values_list("membership__client_file_id", flat=True)
        )
        # Active clients without recent notes
        needs_attention = []
        # Optimization: Filter in DB and limit to 10 immediately (PERF-CLI1)
        # This avoids fetching and decrypting names for up to 200 clients
        # when only 10 are displayed.
        attention_qs = accessible.filter(status="active").exclude(
            pk__in=clients_with_recent_notes
        )
        needs_attention_count = attention_qs.count()

        for c in attention_qs[:10]:
            needs_attention.append({
                "client": c,
                "name": f"{c.first_name} {c.last_name}",
            })

    # --- Organization header branding ---
    site_settings = InstanceSetting.get_all()
    org_name = (
        site_settings.get("product_name")
        or site_settings.get("organization_name")
        or "KoNote"
    )

    # --- Accessible programs for search filters ---
    accessible_programs = _get_accessible_programs(request.user, active_program_ids=active_ids)

    # Show create button if user's role grants client.create permission
    # (receptionist has ALLOW — front desk does intake)
    from apps.auth_app.permissions import DENY, PERMISSIONS
    can_create = PERMISSIONS.get(user_role, {}).get("client.create", DENY) != DENY

    # --- DASH-ROLES1: Fetch role-specific dashboard data ---
    pm_program_stats = None
    executive_data = None

    if is_pm or is_executive:
        from apps.clients.dashboard_views import (
            _get_executive_inline_data,
            _get_pm_summary_data,
        )
        from apps.clients.views import get_client_queryset

        user_program_ids = list(
            UserProgramRole.objects.filter(
                user=request.user, status="active"
            ).values_list("program_id", flat=True)
        )
        base_client_ids = set(
            get_client_queryset(request.user).values_list("pk", flat=True)
        )

        if is_executive:
            executive_data = _get_executive_inline_data(
                request.user, user_program_ids, base_client_ids,
            )
        elif is_pm:
            pm_program_stats = _get_pm_summary_data(
                request.user, user_program_ids, base_client_ids,
            )

    unfinished_notes = [
        draft for draft in NoteDraft.current().filter(user=request.user).select_related("client_file")[:10]
        if get_client_or_403(request, draft.client_file_id)
    ]

    record_shown(i["client"].pk for i in [*recent_clients, *needs_attention])
    record_shown(draft.client_file_id for draft in unfinished_notes)
    return render(request, "clients/home.html", {
        "results": [],
        "query": "",
        "recent_clients": recent_clients,
        "unfinished_notes": unfinished_notes,
        "active_count": active_count,
        "total_count": total_count,
        "active_alerts": active_alerts,
        "alert_count": alert_count,
        "notes_today_count": notes_today_count,
        "needs_attention": needs_attention,
        "needs_attention_count": needs_attention_count,
        "pending_follow_ups": pending_follow_ups,
        "follow_up_count": follow_up_count,
        "today": timezone.localdate(),
        "org_name": org_name,
        "accessible_programs": accessible_programs,
        "can_create": can_create,
        "is_receptionist": is_receptionist,
        "is_pm": is_pm,
        "is_executive": is_executive,
        "pm_program_stats": pm_program_stats,
        "executive_data": executive_data,
    })


urlpatterns = [
    path("", home, name="home"),
]
