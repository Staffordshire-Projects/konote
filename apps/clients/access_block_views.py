"""Pages for blocking a worker from a client's file (see access_blocks.py)."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _

from apps.auth_app.decorators import admin_required, requires_permission
from apps.programs.access import get_client_or_403, get_program_from_client
from konote.utils import get_client_ip
from konote.viewed_clients import record_shown

from .access_blocks import (
    AlreadyBlocked,
    block_worker,
    blocks_visible_to,
    is_primary_worker,
    lift_block,
)
from .forms import AdminBlockWorkerForm, BlockWorkerForm, LiftBlockForm


def _save_block(request, client, form, show_file):
    """Make the block and say what the person who made it should do next."""
    worker = form.cleaned_data["worker"]
    try:
        block_worker(
            client, worker, form.cleaned_data["reason"],
            by=request.user, ip_address=get_client_ip(request),
        )
    except AlreadyBlocked:
        messages.info(request, _("This worker is already blocked from the file."))
        return
    messages.success(
        request,
        _("%(name)s can no longer open this file or see it in lists.")
        % {"name": worker.get_display_name()},
    )
    if show_file and is_primary_worker(client, worker):
        messages.warning(
            request,
            _("%(name)s is still named as the main worker. Choose someone else, "
              "so that the work does not go unnoticed.") % {"name": worker.get_display_name()},
        )
    if worker.is_admin:
        messages.warning(
            request,
            _("%(name)s is an administrator, and administrators can read the audit log "
              "and manage accounts. If this is a safety concern, remove their "
              "administrator access as well.") % {"name": worker.get_display_name()},
        )


def _save_lift(request, block, form):
    if lift_block(
        block, form.cleaned_data["reason"],
        by=request.user, ip_address=get_client_ip(request),
    ):
        messages.success(
            request,
            _("The block on %(name)s has been lifted.") % {"name": block.user.get_display_name()},
        )
    else:
        messages.info(request, _("This block had already been lifted."))


# --- Program managers, inside the client's file ---

@login_required
@requires_permission("access_block.manage", get_program_from_client)
def client_block_list(request, client_id):
    """List the workers blocked from this file, and block another."""
    client = get_client_or_403(request, client_id)
    if client is None:
        return HttpResponseForbidden(_("You do not have access to this participant."))

    form = BlockWorkerForm(request.POST or None, user=request.user, client=client)
    if request.method == "POST" and form.is_valid():
        blocks_self = form.cleaned_data["worker"] == request.user
        _save_block(request, client, form, show_file=True)
        if blocks_self:
            return redirect("clients:client_list")
        return redirect("clients:client_block_list", client_id=client.pk)

    blocks = blocks_visible_to(request.user).filter(client_file=client)
    return render(request, "clients/access_blocks/client_block_list.html", {
        "client": client,
        "form": form,
        "active_blocks": [b for b in blocks if b.is_active],
        "ended_blocks": [b for b in blocks if not b.is_active],
        "nav_active": "clients",
    })


@login_required
@requires_permission("access_block.manage", get_program_from_client)
def client_block_lift(request, client_id, block_id):
    """Ask for a reason, then lift one block."""
    client = get_client_or_403(request, client_id)
    if client is None:
        return HttpResponseForbidden(_("You do not have access to this participant."))
    block = get_object_or_404(
        blocks_visible_to(request.user), pk=block_id, client_file=client, is_active=True,
    )
    form = LiftBlockForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        _save_lift(request, block, form)
        return redirect("clients:client_block_list", client_id=client.pk)
    return render(request, "clients/access_blocks/client_block_lift.html", {
        "client": client,
        "access_block": block,
        "form": form,
        "nav_active": "clients",
    })


# --- Administrators, by record ID ---
#
# For when the manager is the person in conflict, or nobody else can open the
# file. An administrator may have no right to know who the client is, so these
# pages show the record ID only: no name, and none of the reasons.

@login_required
@admin_required
def admin_block_list(request):
    """List every block by record ID, and block a worker from a file."""
    form = AdminBlockWorkerForm(request.POST or None, user=request.user)
    if request.method == "POST" and form.is_valid():
        _save_block(request, form.cleaned_data["client"], form, show_file=False)
        return redirect("access_block_admin_list")

    page = Paginator(blocks_visible_to(request.user), 50).get_page(request.GET.get("page"))
    record_shown([block.client_file_id for block in page])
    return render(request, "clients/access_blocks/admin_block_list.html", {
        "form": form,
        "page": page,
        "nav_active": "admin",
    })


@login_required
@admin_required
def admin_block_lift(request, block_id):
    """Ask for a reason, then lift one block."""
    block = get_object_or_404(blocks_visible_to(request.user), pk=block_id, is_active=True)
    record_shown([block.client_file_id])
    form = LiftBlockForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        _save_lift(request, block, form)
        return redirect("access_block_admin_list")
    return render(request, "clients/access_blocks/admin_block_lift.html", {
        "access_block": block,
        "form": form,
        "nav_active": "admin",
    })
