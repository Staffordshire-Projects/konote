"""Delete files whose 24-hour safety window has passed, for every agency on the
server. Run hourly by the ops container."""
import logging

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from apps.clients.erasure import execute_scheduled_erasure
from apps.clients.models import ErasureRequest
from apps.tenants.schemas import run_for_each

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Permanently delete client files whose approved deletion is due."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Show what would be executed without making changes.",
        )

    def handle(self, *args, **options):
        self.dry_run = options.get("dry_run", False)
        self.count = 0
        self.failed = []
        failed_schemas = run_for_each(self._run_due)

        action = "Would execute" if self.dry_run else "Executed"
        self.stdout.write(self.style.SUCCESS(f"{action} {self.count} pending erasure(s)."))
        if self.failed or failed_schemas:
            # A failure must reach whoever watches the server, not only the log
            names = [*self.failed, *(f"agency {name}" for name in failed_schemas)]
            raise CommandError(f"Could not complete: {', '.join(names)}")

    def _run_due(self):
        """Delete what is due for one agency."""
        pending = ErasureRequest.objects.filter(
            status="scheduled",
            scheduled_execution_at__lte=timezone.now(),
        ).select_related("client_file")

        for er in pending:
            if self.dry_run:
                self.stdout.write(
                    f"[DRY RUN] Would execute {er.erasure_code} "
                    f"(scheduled for {er.scheduled_execution_at})"
                )
                self.count += 1
                continue

            try:
                execute_scheduled_erasure(er)
                logger.info("Erasure %s executed successfully.", er.erasure_code)
                self.count += 1
            except Exception:
                logger.exception("Failed to execute erasure %s", er.erasure_code)
                self.failed.append(er.erasure_code)
