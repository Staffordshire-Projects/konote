"""Client data deletion: requests, approvals and the deletion itself.

Views call these functions; they never call client.delete() directly.

There is one kind of deletion. Once a program manager in each of the client's
programs has approved, the file is deleted after a 24-hour safety window.
Only the request survives, with record counts and no identifying information.
"""
import logging
from datetime import timedelta

from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.auth_app.constants import ROLE_PROGRAM_MANAGER

logger = logging.getLogger(__name__)

# Time between the last approval and the deletion, when it can be cancelled
SAFETY_WINDOW = timedelta(hours=24)


def build_data_summary(client_file):
    """Build a statistical summary for a ClientFile.

    Returns a dict of integer counts and non-PII metadata.
    Used to populate ErasureRequest.data_summary at request time.
    This data forms the statistical tombstone that survives after erasure.
    """
    from apps.events.models import Alert, Event
    from apps.notes.models import MetricValue, ProgressNote
    from apps.plans.models import PlanSection, PlanTarget

    from .models import ClientDetailValue, ClientProgramEnrolment

    # Record counts (existing)
    summary = {
        "progress_notes": ProgressNote.objects.filter(client_file=client_file).count(),
        "plan_sections": PlanSection.objects.filter(client_file=client_file).count(),
        "plan_targets": PlanTarget.objects.filter(client_file=client_file).count(),
        "events": Event.objects.filter(client_file=client_file).count(),
        "alerts": Alert.objects.filter(client_file=client_file).count(),
        "custom_field_values": ClientDetailValue.objects.filter(client_file=client_file).count(),
        "enrolments": ClientProgramEnrolment.objects.filter(client_file=client_file).count(),
        "metric_values": MetricValue.objects.filter(
            progress_note_target__progress_note__client_file=client_file
        ).count(),
    }

    # Program names (not PII — program names are organisational, not personal)
    enrolments = ClientProgramEnrolment.objects.filter(
        client_file=client_file,
    ).select_related("program")
    summary["programs"] = list({e.program.name for e in enrolments if e.program})

    # Service period (earliest enrolment → latest activity)
    first_enrolment = enrolments.order_by("enrolled_at").first()
    if first_enrolment and first_enrolment.enrolled_at:
        summary["service_period_start"] = first_enrolment.enrolled_at.isoformat()
    last_note = ProgressNote.objects.filter(
        client_file=client_file,
    ).order_by("-created_at").first()
    if last_note:
        summary["service_period_end"] = last_note.created_at.isoformat()

    # Outcome summary (target status counts)
    targets = PlanTarget.objects.filter(client_file=client_file)
    if targets.exists():
        from collections import Counter
        status_counts = Counter(targets.values_list("status", flat=True))
        summary["outcome_summary"] = dict(status_counts)

    # Portal data counts
    try:
        from apps.portal.models import (
            CorrectionRequest, ParticipantJournalEntry,
            ParticipantMessage, StaffPortalNote,
        )
        summary["portal_journal_entries"] = ParticipantJournalEntry.objects.filter(
            client_file=client_file
        ).count()
        summary["portal_messages"] = ParticipantMessage.objects.filter(
            client_file=client_file
        ).count()
        summary["portal_correction_requests"] = CorrectionRequest.objects.filter(
            client_file=client_file
        ).count()
        summary["portal_staff_notes"] = StaffPortalNote.objects.filter(
            client_file=client_file
        ).count()
        summary["has_portal_account"] = hasattr(client_file, "portal_account")
    except ImportError:
        pass

    return summary


def get_deletion_block(client_file):
    """Return why this client's file may not be deleted yet, or "".

    A retention date in the future blocks deletion. No date does not: the
    form asks the manager to check the agency's policy first.
    """
    expires = client_file.retention_expires
    if expires and expires > timezone.localdate():
        return _(
            "This file must be kept until %(date)s, the end of its retention period."
        ) % {"date": expires}
    return ""


def get_required_programs(client_file):
    """Return list of programs that need PM approval for this client.

    Logic (never returns empty):
    1. Active enrolments (status="active")
    2. If empty: historical enrolments (any status)
    3. If still empty: all active programs (any PM can approve)
    """
    from apps.programs.models import Program

    from .models import ClientProgramEnrolment

    # 1. Active enrolments
    active_program_ids = list(
        ClientProgramEnrolment.objects.filter(
            client_file=client_file, status="active",
        ).values_list("program_id", flat=True).distinct()
    )
    if active_program_ids:
        return list(Program.objects.filter(pk__in=active_program_ids, status="active").values_list("pk", flat=True))

    # 2. Historical enrolments (includes unenrolled)
    historical_program_ids = list(
        ClientProgramEnrolment.objects.filter(
            client_file=client_file,
        ).values_list("program_id", flat=True).distinct()
    )
    if historical_program_ids:
        active_programs = list(
            Program.objects.filter(pk__in=historical_program_ids, status="active").values_list("pk", flat=True)
        )
        if active_programs:
            return active_programs

    # 3. Safety net: any active program (so at least one PM must approve)
    any_program = Program.objects.filter(status="active").values_list("pk", flat=True).first()
    if any_program:
        return [any_program]

    # Should never happen — there must be at least one program in the system
    raise ValueError("Cannot determine approval requirements: no active programs exist.")


def check_all_approved(erasure_request):
    """Check whether all required programs have an approval.

    Uses count-based comparison to handle edge case of deleted programs.
    """
    required_count = len(erasure_request.programs_required)
    approval_count = erasure_request.approvals.count()
    return approval_count >= required_count


def is_deadlocked(erasure_request):
    """Check if the requester is the only active PM for all remaining unapproved programs.

    Returns True if an admin fallback is needed to break the deadlock.
    """
    from apps.programs.models import UserProgramRole

    from .models import ClientAccessBlock

    if erasure_request.status != "pending":
        return False

    requester = erasure_request.requested_by
    if requester is None:
        return False

    # Find programs that still need approval
    approved_program_ids = set(
        erasure_request.approvals.values_list("program_id", flat=True)
    )
    remaining_program_ids = [
        pk for pk in erasure_request.programs_required
        if pk not in approved_program_ids
    ]

    if not remaining_program_ids:
        return False  # All approved, not deadlocked

    # A manager blocked from the client cannot approve
    blocked = ClientAccessBlock.objects.filter(
        client_file=erasure_request.client_file_id, is_active=True,
    ).values("user_id")

    # For each remaining program, check if there's an active PM who isn't the requester
    for program_id in remaining_program_ids:
        other_pms = UserProgramRole.objects.filter(
            program_id=program_id,
            role=ROLE_PROGRAM_MANAGER,
            status="active",
        ).exclude(user=requester).exclude(user__in=blocked)
        if other_pms.exists():
            return False  # At least one other PM can approve this program

    return True  # Requester is the only PM for all remaining programs


def record_approval(erasure_request, user, program, ip_address, review_notes=""):
    """Record a PM's approval for one program and schedule the deletion if all have approved.

    Uses select_for_update() to prevent concurrent double-execution.

    Returns:
        tuple: (approval, executed) — the ErasureApproval and whether deletion was scheduled.

    Raises:
        ValueError: If request isn't pending, user can't approve, etc.
    """
    from .models import ErasureApproval

    with transaction.atomic():
        # Lock the request row to prevent concurrent double-execution
        er = type(erasure_request).objects.select_for_update().get(pk=erasure_request.pk)

        if er.status != "pending":
            raise ValueError(f"Cannot approve — status is '{er.status}', not 'pending'.")

        if er.requested_by == user and not _is_admin_fallback(er, user):
            raise ValueError(_("You cannot approve your own erasure request."))

        # Approvals are counted, so one from an unrelated program must not count
        if program.pk not in er.programs_required:
            raise ValueError(_("This program's approval is not needed for this request."))

        # Check this program hasn't already been approved
        if er.approvals.filter(program=program).exists():
            raise ValueError(f"Program '{program.name}' has already been approved.")

        # Create the approval record
        approval = ErasureApproval.objects.create(
            erasure_request=er,
            program=program,
            approved_by=user,
            approved_by_display=user.get_display_name(),
            review_notes=review_notes,
        )

        # Log the individual approval
        _log_audit(
            user=user,
            action="update",
            resource_type="erasure_approval",
            resource_id=er.pk,
            ip_address=ip_address,
            metadata={
                "client_pk": er.client_pk,
                "program_id": program.pk,
                "program_name": program.name,
                "approval_id": approval.pk,
            },
        )

        # Check if all programs are now approved
        if check_all_approved(er):
            execute_erasure(er, ip_address)
            return approval, True

    return approval, False


def execute_erasure(erasure_request, ip_address):
    """Schedule the deletion once every required program has approved.

    Nothing is deleted yet. The ``execute_pending_erasures`` command, run
    every hour by the ops container, deletes the file after 24 hours. Until
    then a program manager or administrator can cancel.

    Must be called within a transaction (record_approval wraps it).
    """
    if erasure_request.erasure_tier != "full_erasure":
        raise ValueError(_(
            "This request uses an option that is no longer offered. "
            "Cancel it and make a new request."
        ))
    client = erasure_request.client_file
    if client is None:
        raise ValueError("Client file no longer exists.")

    # Write audit FIRST: if this fails, scheduling doesn't proceed
    _log_erasure_audit(erasure_request, client.pk, "scheduled", ip_address)

    erasure_request.status = "scheduled"
    erasure_request.scheduled_execution_at = timezone.now() + SAFETY_WINDOW
    erasure_request.save(update_fields=["status", "scheduled_execution_at"])


def _log_erasure_audit(erasure_request, client_pk, action, ip_address):
    """Write the audit log entry for an erasure execution.

    Raises on failure — erasure must not proceed without an audit trail.
    """
    _log_audit(
        user=None,
        action=action,
        resource_type="client_erasure",
        resource_id=client_pk,
        ip_address=ip_address,
        metadata={
            "erasure_request_id": erasure_request.pk,
            "erasure_code": erasure_request.erasure_code,
            "erasure_tier": erasure_request.erasure_tier,
            "requested_by": erasure_request.requested_by_display,
            "reason_category": erasure_request.reason_category,
            "data_summary": erasure_request.data_summary,
            "programs_required": erasure_request.programs_required,
            "approvals": [
                {"program_id": a.program_id, "approved_by": a.approved_by_display}
                for a in erasure_request.approvals.all()
            ],
        },
    )


def execute_scheduled_erasure(erasure_request, ip_address=None):
    """Permanently delete the client's file and everything linked to it.

    Called by the ``execute_pending_erasures`` command after the 24-hour
    window. Only the request itself survives: its code, dates, approvals and
    record counts, without the client's record number.
    """
    with transaction.atomic():
        er = type(erasure_request).objects.select_for_update().get(pk=erasure_request.pk)
        if er.status != "scheduled":
            return  # Cancelled or already done since the list was read

        client = er.client_file
        if client is not None:
            # Write audit FIRST: if this fails, nothing is deleted
            _log_erasure_audit(er, client.pk, "delete", ip_address)
            export_files = _delete_client_records(client)
        else:
            export_files = []

        er.status = "approved"
        er.completed_at = timezone.now()
        er.client_file = None
        er.client_record_id = ""
        er.save(update_fields=["status", "completed_at", "client_file", "client_record_id"])

        # Files cannot be rolled back, so remove them only once the rest is saved
        transaction.on_commit(lambda: _remove_files(export_files))


def _delete_client_records(client):
    """Delete a client and the linked records that a plain delete leaves behind.

    Most records go with the client file (CASCADE). The ones handled here
    only lose their link to it (SET_NULL) and would keep names or answers.
    Returns the paths of export files to remove.
    """
    import json

    from apps.circles.models import Circle, CircleMembership
    from apps.groups.models import GroupMembership
    from apps.registration.models import RegistrationSubmission
    from apps.reports.models import SecureExportLink

    from .models import ClientFile, ClientMerge, ErasureRequest

    # Duplicate files that were merged into this one describe the same person
    merged = ClientFile.objects.filter(merges_archived__kept_client=client)
    file_ids = {client.pk, *merged.values_list("pk", flat=True)}

    RegistrationSubmission.objects.filter(client_file_id__in=file_ids).delete()
    GroupMembership.objects.filter(client_file_id__in=file_ids).delete()

    circle_ids = list(
        CircleMembership.objects.filter(client_file_id__in=file_ids)
        .values_list("circle_id", flat=True)
    )
    CircleMembership.objects.filter(client_file_id__in=file_ids).delete()
    # A family circle with no participant left holds only relatives' names
    Circle.objects.filter(pk__in=circle_ids).exclude(
        memberships__client_file__isnull=False,
    ).delete()

    ClientMerge.objects.filter(kept_client_pk__in=file_ids).update(
        kept_record_id="", archived_record_id="",
    )
    ErasureRequest.objects.filter(client_pk__in=file_ids).update(client_record_id="")

    # Exports of this one person that are still waiting to be downloaded
    paths = []
    for link in SecureExportLink.objects.filter(export_type="individual_client"):
        try:
            exported = json.loads(link.filters_json).get("client_id")
        except (ValueError, AttributeError):
            continue
        if exported in file_ids:
            paths.append(link.file_path)
            link.delete()

    ClientFile.objects.filter(pk__in=file_ids).delete()
    return paths


def _remove_files(paths):
    """Remove export files from disk; a file already gone is fine."""
    import os

    for path in paths:
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        except OSError:
            logger.exception("Could not remove an export file after a deletion.")


def _is_admin_fallback(erasure_request, user):
    """Check if this is a valid admin fallback approval (deadlock scenario)."""
    return getattr(user, "is_admin", False) and is_deadlocked(erasure_request)


def _log_audit(user, action, resource_type, resource_id, ip_address, metadata=None):
    """Write an audit log entry to the separate audit database."""
    from apps.audit.models import AuditLog

    AuditLog.objects.using("audit").create(
        event_timestamp=timezone.now(),
        user_id=user.pk if user else None,
        user_display=user.get_display_name() if user else "[system]",
        ip_address=ip_address or None,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        is_demo_context=getattr(user, "is_demo", False) if user else False,
        metadata=metadata or {},
    )
