"""Audit logging middleware — logs state-changing requests and client views."""
import logging
import re

from django.utils import timezone

from konote.utils import get_client_ip
from konote.viewed_clients import format_client_ids, tracking

logger = logging.getLogger(__name__)

# HTTP methods that change state
AUDITABLE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}

# URL patterns for client record views (GET requests to log for compliance)
# Includes both main app and Django admin paths.
CLIENT_VIEW_PATTERNS = [
    re.compile(r"^/participants/(\d+)/?$"),                      # /participants/123/
    re.compile(r"^/participants/(\d+)/"),                         # /participants/123/anything
    re.compile(r"^/django-admin/clients/clientfile/(\d+)/"),     # Django admin client view
]


class AuditMiddleware:
    """
    Automatically log HTTP requests to the audit database.

    Logs:
    - All state-changing requests (POST/PUT/PATCH/DELETE)
    - Every page or file that shows a client, with the clients shown
      (see konote/viewed_clients.py)
    - Failed access attempts (403) on client records — critical for DV audit trails

    Captures: user, action, path, IP address, timestamp, confidential context.
    Detailed field-level changes are logged via model signals in the audit app.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        with tracking() as client_ids:
            response = self.get_response(request)
        request.shown_client_ids = client_ids

        # Log portal participant access
        if hasattr(request, "participant_user") and request.participant_user:
            if request.method in AUDITABLE_METHODS or request.path.startswith("/my/"):
                self._log_portal_request(request, response)
            return response

        if not hasattr(request, "user") or not request.user.is_authenticated:
            return response

        # Log failed access attempts on client records (403) — DV audit signal
        if response.status_code == 403 and self._extract_client_id(request) is not None:
            self._log_request(request, response, action="access_denied")
            return response

        # Skip other error responses
        if response.status_code >= 400:
            return response

        # Views set this for requests that change no record
        if getattr(request, "skip_audit", False):
            return response

        # Log state-changing requests
        if request.method in AUDITABLE_METHODS:
            self._log_request(request, response, action=request.method.lower())

        # Log every page that shows a client (PIPEDA, healthcare regs)
        elif request.method == "GET" and (client_ids or self._extract_client_id(request) is not None):
            self._log_request(request, response, action="view")

        return response

    def _extract_client_id(self, request):
        """The client named in the address, whichever part of KoNote it is."""
        for pattern in CLIENT_VIEW_PATTERNS:
            match = pattern.match(request.path)
            if match:
                return int(match.group(1))
        match = getattr(request, "resolver_match", None)
        client_id = match.kwargs.get("client_id") if match else None
        return client_id if isinstance(client_id, int) else None

    def _any_confidential(self, client_ids):
        """Whether any of these clients is in a confidential program."""
        from apps.clients.models import ClientProgramEnrolment

        return ClientProgramEnrolment.objects.filter(
            client_file_id__in=client_ids, program__is_confidential=True, status="active",
        ).exists()

    def _check_confidential_context(self, client_id):
        """Check if client is enrolled in any confidential program.

        Returns (is_confidential, program_id) tuple.
        """
        if client_id is None:
            return False, None
        try:
            from apps.clients.models import ClientProgramEnrolment
            enrolment = ClientProgramEnrolment.objects.filter(
                client_file_id=client_id,
                program__is_confidential=True,
                status="active",
            ).select_related("program").first()
            if enrolment:
                return True, enrolment.program_id
        except Exception:
            pass
        return False, None

    def _get_user_role(self, user, client_id):
        """Get user's role for the client's program (for audit metadata)."""
        if client_id is None:
            return None
        try:
            from apps.clients.models import ClientProgramEnrolment
            from apps.programs.models import UserProgramRole

            # Get programs the client is enrolled in
            client_program_ids = ClientProgramEnrolment.objects.filter(
                client_file_id=client_id, status="active",
            ).values_list("program_id", flat=True)

            # Get user's role in any of those programs
            role = UserProgramRole.objects.filter(
                user=user, program_id__in=client_program_ids, status="active",
            ).first()
            if role:
                return role.get_role_display()
        except Exception:
            pass
        return None

    def _get_tenant_schema(self, request):
        """Get the current tenant schema name from the request, if available."""
        tenant = getattr(request, "tenant", None)
        if tenant is not None:
            return getattr(tenant, "schema_name", "")
        return ""

    def _log_request(self, request, response, action):
        """Write an audit log entry."""
        try:
            from apps.audit.models import AuditLog

            # Check confidential context for client views
            client_id = self._extract_client_id(request)
            shown = set(getattr(request, "shown_client_ids", ()))
            if client_id:
                shown.add(client_id)
            elif len(shown) == 1:
                client_id = next(iter(shown))
            is_confidential, conf_program_id = self._check_confidential_context(client_id)
            if len(shown) > 1 and not is_confidential:
                # A list with anyone from a confidential program counts too
                is_confidential = self._any_confidential(shown)

            # Get user role for audit accountability
            user_role = self._get_user_role(request.user, client_id) if client_id else None

            metadata = {
                "path": request.path,
                "status_code": response.status_code,
            }
            if shown:
                metadata["clients_shown"] = format_client_ids(shown)
            if user_role:
                metadata["user_role"] = user_role

            AuditLog.objects.using("audit").create(
                event_timestamp=timezone.now(),
                user_id=request.user.id,
                user_display=request.user.get_display_name(),
                ip_address=self._get_client_ip(request),
                action=action,
                resource_type=self._extract_resource_type(request.path),
                resource_id=self._extract_resource_id(request.path),
                program_id=conf_program_id,
                is_demo_context=getattr(request.user, "is_demo", False),
                is_confidential_context=is_confidential,
                tenant_schema=self._get_tenant_schema(request),
                metadata=metadata,
            )
        except Exception as e:
            # Audit logging should never break the application, but log the failure
            logger.error("Audit logging failed for %s %s: %s", request.method, request.path, e)

    def _get_client_ip(self, request):
        """Get client IP, respecting X-Forwarded-For from reverse proxy."""
        return get_client_ip(request)

    def _extract_resource_type(self, path):
        """Extract resource type from URL path (e.g., /clients/5/ -> client)."""
        parts = [p for p in path.strip("/").split("/") if p]
        return parts[0] if parts else "unknown"

    def _extract_resource_id(self, path):
        """Extract numeric resource ID from URL path if present."""
        parts = path.strip("/").split("/")
        for part in parts:
            if part.isdigit():
                return int(part)
        return None

    def _log_portal_request(self, request, response):
        """Log portal participant access to audit database."""
        try:
            from apps.audit.models import AuditLog
            action = request.method.lower() if request.method in AUDITABLE_METHODS else "view"
            AuditLog.objects.using("audit").create(
                event_timestamp=timezone.now(),
                user_id=None,
                user_display=f"Portal: {request.participant_user.pk}",
                ip_address=self._get_client_ip(request),
                action=action,
                resource_type="portal",
                resource_id=None,
                program_id=None,
                is_demo_context=False,
                is_confidential_context=False,
                tenant_schema=self._get_tenant_schema(request),
                metadata={
                    "path": request.path,
                    "status_code": response.status_code,
                    "participant_user_id": str(request.participant_user.id),
                    "portal_access": True,
                },
            )
        except Exception as e:
            logger.error("Portal audit logging failed for %s %s: %s", request.method, request.path, e)
