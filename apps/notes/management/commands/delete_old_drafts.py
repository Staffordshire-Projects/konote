"""Delete note drafts that nobody came back to, for every agency on the server."""
from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from apps.notes.models import NoteDraft
from apps.tenants.schemas import run_for_each


class Command(BaseCommand):
    help = f"Delete note drafts older than {NoteDraft.KEEP_DAYS} days."

    def handle(self, *args, **options):
        self.count = 0
        failed = run_for_each(self._delete)
        self.stdout.write(f"Deleted {self.count} old note draft(s).")
        if failed:
            raise CommandError(f"Could not complete for: {', '.join(failed)}")

    def _delete(self):
        limit = timezone.now() - timedelta(days=NoteDraft.KEEP_DAYS)
        count, _ = NoteDraft.objects.filter(updated_at__lt=limit).delete()
        self.count += count
