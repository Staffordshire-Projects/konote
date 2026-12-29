"""Delete note drafts that nobody came back to."""
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.notes.models import NoteDraft


class Command(BaseCommand):
    help = f"Delete note drafts older than {NoteDraft.KEEP_DAYS} days."

    def handle(self, *args, **options):
        limit = timezone.now() - timedelta(days=NoteDraft.KEEP_DAYS)
        count, _ = NoteDraft.objects.filter(updated_at__lt=limit).delete()
        self.stdout.write(f"Deleted {count} old note draft(s).")
