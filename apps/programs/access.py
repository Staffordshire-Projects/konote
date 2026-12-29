"""Shared helpers for program-scoped data access.

All views that need to check program access or filter data by program
should import from here instead of duplicating the logic.
"""
import logging

from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils.translation import gettext as _

from apps.clients.models import ClientFile, ClientProgramEnrolment, ServiceEpisode

from .models import Program, UserProgramRole
from konote.viewed_clients import record_shown

logger = logging.getLogger(__name__)


def get_user_program_ids(user, active_program_ids=None):
    """Return set of program IDs the user has active roles in.

    If active_program_ids is provided (from CONF9 context switcher),
    narrows to those programs only.
    """
    if active_program_ids:
        return active_program_ids
    return set(
        UserProgramRole.objects.filter(user=user, status="active")
        .values_list("program_id", flat=True)
    )


def get_blocked_client_ids(user):
    """Return a subquery of client IDs this user is blocked from.

    ClientAccessBlock (DV safety, conflict of interest) overrides program
    roles. Views for one client check it in get_client_or_403(); any view
    that lists several clients, or anything about them, must exclude these.
    """
    from apps.clients.models import ClientAccessBlock

    return ClientAccessBlock.objects.filter(
        user=user, is_active=True,
    ).values("client_file_id")


def get_visible_program_ids(user, client, active_program_ids=None):
    """Return the program IDs whose work this user may see for this client.

    Always limited to the user's own programs. When cross-program sharing is
    off for the client, narrows to the single viewing program, the same rule
    apply_consent_filter() uses for notes.
    """
    from apps.clients.dashboard_views import _get_feature_flags

    program_ids = set(get_user_program_ids(user, active_program_ids))
    agency_shares = _get_feature_flags().get("cross_program_note_sharing", True)
    if should_share_across_programs(client, agency_shares):
        return program_ids
    viewing_program = _resolve_viewing_program(user, client, active_program_ids)
    return {viewing_program.pk} if viewing_program else set()


def in_programs(program_ids, field="author_program"):
    """Return a Q limiting records to ``program_ids``, plus legacy records.

    ``field`` is the path to the program foreign key: ``author_program`` for
    notes, events, alerts and messages, ``program`` for plan sections,
    ``plan_section__program`` for goals. Legacy records with no program stay
    visible to everyone who may open the client's file.
    """
    return Q(**{f"{field}_id__in": program_ids}) | Q(**{f"{field}__isnull": True})


def get_accessible_programs(user, active_program_ids=None):
    """Return Program queryset the user can access.

    Admins without program roles get no programs (they manage system config,
    not client data). If active_program_ids is provided (CONF9), narrows to
    those programs only.
    """
    if active_program_ids:
        return Program.objects.filter(pk__in=active_program_ids, status="active")
    if user.is_admin:
        admin_program_ids = UserProgramRole.objects.filter(
            user=user, status="active"
        ).values_list("program_id", flat=True)
        if admin_program_ids:
            return Program.objects.filter(pk__in=admin_program_ids, status="active")
        return Program.objects.none()
    return Program.objects.filter(
        pk__in=UserProgramRole.objects.filter(
            user=user, status="active"
        ).values_list("program_id", flat=True),
        status="active",
    )


def get_author_program(user, client, permission_key=None, active_program_ids=None):
    """Return the best shared program for this user+client, or None.

    When permission_key is provided (from the decorator), prefers a program
    where the user's role actually grants that permission.  This prevents
    a higher-ranked role that *denies* a specific action from shadowing a
    lower-ranked role that allows it.

    Without permission_key, falls back to the highest-ranked role (used
    when tagging notes/events with their authoring program after access
    has already been checked).

    When active_program_ids is provided (CONF9 context switcher), prefers a
    program the user is currently working in, so new records are filed under
    the program shown on screen.
    """
    from apps.auth_app.constants import ROLE_RANK

    user_roles = UserProgramRole.objects.filter(
        user=user, status="active"
    ).values_list("program_id", "role")
    client_program_ids = set(
        ClientProgramEnrolment.objects.filter(
            client_file=client, status__in=ServiceEpisode.ACCESSIBLE_STATUSES
        ).values_list("program_id", flat=True)
    )

    # Collect all shared (program_id, role) pairs
    shared = [
        (pid, role) for pid, role in user_roles if pid in client_program_ids
    ]
    if not shared:
        return None
    if active_program_ids:
        shared = [pair for pair in shared if pair[0] in active_program_ids] or shared

    if permission_key:
        from apps.auth_app.permissions import can_access, DENY
        # Prefer programs where the role grants the permission
        allowed = [
            (pid, role) for pid, role in shared
            if can_access(role, permission_key) != DENY
        ]
        pool = allowed if allowed else shared
    else:
        pool = shared

    # Pick highest-ranked role from the pool
    best_pid = max(pool, key=lambda pr: ROLE_RANK.get(pr[1], 0))[0]
    return Program.objects.get(pk=best_pid)


def get_working_program(request, client, permission_key=None):
    """Return the program that new work for this client is filed under.

    The same choice as get_author_program(), but it respects the program
    the user has switched to (CONF9). Use this in views when saving.
    """
    return get_author_program(
        request.user, client, permission_key,
        getattr(request, "active_program_ids", None),
    )


def get_program_from_client(request, client_id, **kwargs):
    """Find the best shared program for a client, permission-aware.

    For use as a get_program_fn with @requires_permission decorator.
    The decorator passes permission_key so we can prefer a program
    where the user's role actually grants the needed permission.
    Raises ValueError if no shared program (decorator converts to 403).
    """
    permission_key = kwargs.get("permission_key")
    client = get_object_or_404(ClientFile, pk=client_id)
    # Negative access list (DV safety, conflict of interest) overrides
    # program roles for every view that finds its program through a client.
    if get_blocked_client_ids(request.user).filter(client_file=client).exists():
        raise ValueError("Access to this client has been restricted.")
    program = get_working_program(request, client, permission_key)
    if program is None:
        raise ValueError(f"User has no shared program with client {client_id}")
    return program


def get_program_for_record(request, client_id, program_id, permission_key=None):
    """Return the program whose rules apply to one record in a client's file.

    For use inside a get_program_fn when the record (note, goal, event,
    alert, message) belongs to a program of its own. The user must have a
    role in *that* program: sharing the client through some other program is
    not enough. Legacy records with no program follow the client's rule.
    Raises ValueError if refused (decorator converts to 403).
    """
    program = get_program_from_client(request, client_id, permission_key=permission_key)
    if program_id is None or program.pk == program_id:
        return program
    if program_id not in get_user_program_ids(request.user):
        raise ValueError(_("This record belongs to a program you do not work in."))
    return Program.objects.get(pk=program_id)


def get_client_or_403(request, client_id):
    """Return client if user has access via program roles, otherwise None.

    Checks:
    1. Client exists (404 if not)
    2. Negative access list — blocked users are denied regardless of roles
    3. Demo/real data separation (user.is_demo must match client.is_demo)
    4. User shares at least one active program with the client

    Note: admin status does NOT grant automatic access to client data.
    Admins manage system settings (users, features, terminology) but need
    program roles to access client records, just like everyone else.

    This checks *access* to the client record. Data filtering (which
    programs' notes/events/plans you see) is handled separately in each view.

    All views should use this single canonical function instead of their
    own copies.
    """
    client = get_object_or_404(ClientFile, pk=client_id)
    user = request.user

    # Check negative access list FIRST — overrides all other access
    if get_blocked_client_ids(user).filter(client_file=client).exists():
        return None

    # Demo/real data separation
    if client.is_demo != user.is_demo:
        return None

    # NOTE: admin bypass removed (PERM-S2) — admins need program roles like everyone else

    user_program_ids = set(
        UserProgramRole.objects.filter(user=user, status="active")
        .values_list("program_id", flat=True)
    )
    client_program_ids = set(
        ClientProgramEnrolment.objects.filter(
            client_file=client, status__in=ServiceEpisode.ACCESSIBLE_STATUSES
        ).values_list("program_id", flat=True)
    )
    if user_program_ids & client_program_ids:
        record_shown([client.pk])
        return client
    return None


def build_program_display_context(user, active_program_ids=None):
    """Determine display mode for program grouping in templates.

    Returns dict with:
      show_program_ui: True if user has 2+ accessible programs (show badges/filters)
      show_grouping: True if user has 2+ accessible programs (show group headers)
      accessible_programs: QuerySet of Program objects
      user_program_ids: set of int
    """
    user_program_ids = get_user_program_ids(user, active_program_ids)
    accessible_programs = get_accessible_programs(user, active_program_ids)
    program_count = accessible_programs.count()

    return {
        "show_program_ui": program_count > 1,
        "show_grouping": program_count > 1,
        "accessible_programs": accessible_programs,
        "user_program_ids": user_program_ids,
    }


def should_share_across_programs(client, agency_shares_by_default):
    """Determine if cross-program notes should be visible for this client.

    Combines the agency-level feature toggle with the per-client override.
    Returns True if notes from all shared programs should be visible.

    Logic:
    - client.cross_program_sharing == "consent" -> always share
    - client.cross_program_sharing == "restrict" -> never share
    - client.cross_program_sharing == "default" -> follow agency toggle
    """
    sharing = getattr(client, "cross_program_sharing", "default")
    if sharing == "consent":
        return True
    if sharing == "restrict":
        return False
    return agency_shares_by_default


def _resolve_viewing_program(user, client, active_program_ids=None):
    """Determine the viewing program for consent filtering.

    When the CONF9 context switcher is active with a single program,
    that program is preferred. Otherwise falls back to get_author_program.

    Returns a Program instance or None.
    """
    if active_program_ids and len(active_program_ids) == 1:
        single_pid = next(iter(active_program_ids))
        client_program_ids = set(
            ClientProgramEnrolment.objects.filter(
                client_file=client, status__in=ServiceEpisode.ACCESSIBLE_STATUSES
            ).values_list("program_id", flat=True)
        )
        if single_pid in client_program_ids:
            try:
                return Program.objects.get(pk=single_pid)
            except Program.DoesNotExist:
                pass
    return get_author_program(user, client)


def apply_consent_filter(notes_qs, client, user, user_program_ids,
                         active_program_ids=None):
    """Apply PHIPA cross-program consent filtering to a notes queryset.

    PHIPA: Clinical notes should only be visible across programs when
    the agency or client has enabled sharing. This is the ONLY function
    that should apply consent-based filtering to note querysets.

    If active_program_ids is provided (from CONF9 context switcher), the
    viewing program is narrowed to match the switcher selection.

    Returns (filtered_queryset, viewing_program_name_or_None).
    viewing_program_name is set when filtering is active (for template indicator).

    See: tasks/design-rationale/phipa-consent-enforcement.md
    """
    from apps.clients.dashboard_views import _get_feature_flags

    flags = _get_feature_flags()
    agency_shares = flags.get("cross_program_note_sharing", True)

    if should_share_across_programs(client, agency_shares):
        return notes_qs, None  # No additional filtering needed

    viewing_program = _resolve_viewing_program(user, client, active_program_ids)

    if viewing_program:
        filtered = notes_qs.filter(
            Q(author_program=viewing_program) | Q(author_program__isnull=True)
        )
        return filtered, viewing_program.name

    # No shared program found — fail closed for safety (DRR decision #9)
    logger.warning(
        "apply_consent_filter: no viewing program for user=%s client=%s "
        "(sharing OFF, fail-closed)", user.pk, client.pk,
    )
    return notes_qs.none(), None


def check_note_consent_or_403(note, client, user, active_program_ids=None):
    """Verify a single note is visible given PHIPA consent settings.

    For single-note views (note_detail, note_summary) where we check
    one note rather than filter a queryset.

    Raises PermissionDenied if the note is from a program hidden by
    consent rules.

    See: tasks/design-rationale/phipa-consent-enforcement.md
    """
    from django.core.exceptions import PermissionDenied
    from apps.clients.dashboard_views import _get_feature_flags

    # Legacy notes (no author_program) are always visible
    if note.author_program_id is None:
        return

    # Sharing never opens a note to someone outside the note's own program
    if note.author_program_id not in get_user_program_ids(user):
        raise PermissionDenied(
            _("This note is restricted to a specific program. "
              "Contact your administrator if you need cross-program access.")
        )

    flags = _get_feature_flags()
    agency_shares = flags.get("cross_program_note_sharing", True)

    if should_share_across_programs(client, agency_shares):
        return  # Sharing is on: all of the user's own programs are visible

    viewing_program = _resolve_viewing_program(user, client, active_program_ids)

    if viewing_program is None:
        # No shared program found — fail closed (DRR decision #9)
        logger.warning(
            "check_note_consent_or_403: no viewing program for user=%s "
            "client=%s (fail-closed)", user.pk, client.pk,
        )
        raise PermissionDenied(
            _("This note is restricted to a specific program. "
              "Contact your administrator if you need cross-program access.")
        )

    if note.author_program_id == viewing_program.pk:
        return  # Note is from the viewing program

    raise PermissionDenied(
        _("This note is restricted to a specific program. "
          "Contact your administrator if you need cross-program access.")
    )


