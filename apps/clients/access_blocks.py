"""Block a worker from a client's file, and lift the block.

The rules live here so that both pages (a program manager's, inside the
file, and an administrator's, by record ID) follow the same ones:

- Nobody can lift, or see, a block on themselves.
- A worker and a client are both real or both demo.
- A lifted block is kept, with who lifted it, when and why.
- Every change is written to the audit log. The log gets numbers only:
  the reasons people type stay in the encrypted fields.
"""
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from apps.audit.models import AuditLog
from apps.auth_app.models import User
from apps.programs.access import get_blocked_client_ids

from .models import ClientAccessBlock, ClientFile, ServiceEpisode


class AlreadyBlocked(Exception):
    """The worker already has an active block for this client."""


def blockable_workers(user, client=None):
    """Active users who can still be blocked, from ``client`` if it is given."""
    workers = User.objects.filter(is_active=True, is_demo=user.is_demo)
    if client is not None:
        workers = workers.exclude(
            pk__in=client.access_blocks.filter(is_active=True).values("user_id")
        )
    return workers.order_by("display_name", "username")


def blocks_visible_to(user):
    """Blocks this user may see: never one about them, or a file closed to them."""
    return (
        ClientAccessBlock.objects.filter(client_file__is_demo=user.is_demo)
        .exclude(user=user)
        .exclude(client_file__in=get_blocked_client_ids(user))
        .select_related("user", "client_file", "created_by", "ended_by")
        .order_by("-is_active", "-created_at")
    )


def find_client_by_code(user, code):
    """The client with this record ID, or with file number ``#12``.

    None if there is no such client, if more than one has the record ID, or
    if ``user`` is blocked from the client. The caller must not say which.
    """
    code = code.strip()
    clients = ClientFile.objects.filter(is_demo=user.is_demo).exclude(
        pk__in=get_blocked_client_ids(user)
    )
    if code.startswith("#") and code[1:].isdecimal():
        found = clients.filter(pk=int(code[1:]))
    else:
        found = clients.filter(record_id__iexact=code)
    found = list(found[:2]) if code else []
    return found[0] if len(found) == 1 else None


def block_worker(client, worker, reason, by, ip_address):
    """Close the client's file to the worker, at once."""
    try:
        with transaction.atomic():
            block = ClientAccessBlock.objects.create(
                user=worker, client_file=client, reason=reason, created_by=by,
            )
            _log(block, "create", by, ip_address)
    except IntegrityError as exc:
        raise AlreadyBlocked from exc
    return block


@transaction.atomic
def lift_block(block, reason, by, ip_address):
    """End a block and keep it as history. False if it had already ended."""
    if block.user_id == by.pk:
        raise PermissionError("A block cannot be lifted by the person it is about.")
    block = ClientAccessBlock.objects.select_for_update().get(pk=block.pk)
    if not block.is_active:
        return False
    block.is_active = False
    block.ended_by = by
    block.ended_at = timezone.now()
    block.end_reason = reason
    block.save(update_fields=["is_active", "ended_by", "ended_at", "end_reason"])
    _log(block, "update", by, ip_address)
    return True


def move_blocks(archived, kept):
    """Carry blocks over when two files are merged. Returns how many moved.

    Without this, a worker blocked from one of the files could open the
    merged one. A block the kept file already has stays as it is.
    """
    already = ClientAccessBlock.objects.filter(client_file=kept, is_active=True)
    return ClientAccessBlock.objects.filter(client_file=archived).exclude(
        Q(is_active=True) & Q(user_id__in=list(already.values_list("user_id", flat=True)))
    ).update(client_file=kept)


def is_primary_worker(client, worker):
    """True if a program still names this worker as the client's main worker."""
    return ServiceEpisode.objects.filter(
        client_file=client, primary_worker=worker,
        status__in=ServiceEpisode.ACCESSIBLE_STATUSES,
    ).exists()


def _log(block, action, by, ip_address):
    # No program is recorded, so that only administrators see the entry. A
    # program's managers may include the person who was blocked.
    AuditLog.objects.using("audit").create(
        event_timestamp=timezone.now(),
        user_id=by.pk,
        user_display=by.get_display_name(),
        ip_address=ip_address or None,
        action=action,
        resource_type="client_access_block",
        resource_id=block.pk,
        is_demo_context=by.is_demo,
        new_values={
            "client_id": block.client_file_id,
            "blocked_user_id": block.user_id,
            "is_active": block.is_active,
        },
    )
