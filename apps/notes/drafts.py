"""Unsaved notes, kept encrypted on the server. See NoteDraft and drafts.js."""
import json

from django.http import HttpResponse, HttpResponseBadRequest, JsonResponse
from django.middleware.csrf import get_token

from .models import NoteDraft

MAX_LENGTH = 200_000


def draft_for_page(request, client, kind):
    """The worker's own draft, for the page to offer. None after a failed save."""
    if request.method != "GET":
        return None
    draft = NoteDraft.current().filter(user=request.user, client_file=client, kind=kind).first()
    if draft is None:
        return None
    try:
        return {**json.loads(draft.data), "_savedAt": draft.updated_at.isoformat()}
    except ValueError:  # unreadable
        return None


def discard_draft(user, client, kind):
    NoteDraft.objects.filter(user=user, client_file=client, kind=kind).delete()


def handle_draft_request(request, client, kind):
    """GET: who is signed in, and a fresh form token. POST: keep or drop the draft."""
    # A draft is saved every few seconds. The page that shows the client is
    # already in the audit log, and so is the note once it is saved.
    request.skip_audit = True
    if request.method == "GET":
        return JsonResponse({"user": request.user.pk, "token": get_token(request)})
    try:
        sent = json.loads(request.body)
        owner, data = sent["user"], sent["data"]
    except (ValueError, KeyError, TypeError):
        return HttpResponseBadRequest()
    if owner != request.user.pk:
        # Someone else signed in while this page was open
        return HttpResponse(status=409)
    if data is None:
        discard_draft(request.user, client, kind)
        return HttpResponse(status=204)
    text = json.dumps(data)
    if not isinstance(data, dict) or len(text) > MAX_LENGTH:
        return HttpResponseBadRequest()
    NoteDraft.objects.update_or_create(
        user=request.user, client_file=client, kind=kind, defaults={"data": text})
    return HttpResponse(status=204)
