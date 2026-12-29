"""Move all encrypted data to a new encryption key.

Staff can keep working. The old key stays in use until everything has moved:

    1. Make a new key and save it in your password manager:
       python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"

    2. In .env, put the new key in front of the old one, then restart:
       FIELD_ENCRYPTION_KEY=NEW_KEY,OLD_KEY

    3. Run this command. It can be stopped and run again.
       python manage.py rotate_encryption_key

    4. When it says that everything uses the new key, remove the old key from
       .env and restart. Keep the old key safe for as long as you keep backups
       made with it.
"""
import time
from contextlib import nullcontext

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from konote.fields import encrypted_fields, raw_encrypted_values

BATCH = 100
PAUSE = 5  # seconds between passes


def _schemas_using_main_key():
    """Agencies on a shared server that have no key of their own."""
    if not hasattr(connection, "set_schema"):
        return []
    from django_tenants.utils import schema_exists

    from apps.tenants.models import Agency

    return [
        name for name in Agency.objects.filter(encryption_key__isnull=True)
        .values_list("schema_name", flat=True)
        if name != "public" and schema_exists(name)
    ]


class Command(BaseCommand):
    help = "Re-encrypt everything with the first key in FIELD_ENCRYPTION_KEY."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run", action="store_true",
            help="Count what would be re-encrypted without saving.",
        )

    def handle(self, *args, **options):
        keys = [k.strip() for k in (settings.FIELD_ENCRYPTION_KEY or "").split(",") if k.strip()]
        try:
            fernets = [Fernet(k.encode()) for k in keys]
        except ValueError as exc:
            raise CommandError(f"FIELD_ENCRYPTION_KEY has an invalid key: {exc}")
        if len(set(keys)) < 2:
            raise CommandError(
                "FIELD_ENCRYPTION_KEY must list the new key, then the old one, separated "
                "by a comma. KoNote must be restarted with that setting before this "
                "command is run. Nothing was changed."
            )
        self.new, self.any_key = fernets[0], MultiFernet(fernets)
        self.dry_run = options["dry_run"]
        self.moved = 0

        # A page being saved during a pass may write back text it read before
        # that pass, still under the old key. Repeat until nothing is found.
        while self._pass() and not self.dry_run:
            self.stdout.write("Checking again for records saved in the meantime...")
            time.sleep(PAUSE)
        self._report()

    def _pass(self):
        before, self.unreadable = self.moved, 0
        with raw_encrypted_values():
            for schema in [None, *_schemas_using_main_key()]:
                if schema:
                    from django_tenants.utils import schema_context
                with schema_context(schema) if schema else nullcontext():
                    for model, names in encrypted_fields():
                        self._move_model(model, names)

        return self.moved - before

    def _report(self):
        verb = "would be moved" if self.dry_run else "moved"
        self.stdout.write(f"{self.moved} values {verb} to the new key.")
        if self.unreadable:
            raise CommandError(
                f"{self.unreadable} values listed above cannot be opened with any key in "
                "FIELD_ENCRYPTION_KEY, and were left as they are. If you have an older "
                "key, add it to the end of the list, restart and run this again."
            )
        if self.dry_run:
            self.stdout.write("Every value can be opened. Nothing was saved.")
        else:
            self.stdout.write(self.style.SUCCESS(
                "Everything now uses the new key. Remove the old key from "
                "FIELD_ENCRYPTION_KEY and restart. Keep it safe for as long as you keep "
                "backups made with it."
            ))

    def _move_model(self, model, names):
        manager, last, moved = model._base_manager, None, 0
        while True:
            # Short transactions: staff saving a record wait a moment at most,
            # and never have their change overwritten with older text.
            with transaction.atomic():
                rows = manager.order_by("pk")
                if last is not None:
                    rows = rows.filter(pk__gt=last)
                rows = list(rows.select_for_update(of=("self",))[:BATCH]) if not self.dry_run else list(rows[:BATCH])
                if not rows:
                    break
                for row in rows:
                    changes = {}
                    for name in names:
                        value = self._move_value(row, name)
                        if value:
                            changes[name] = value
                    if changes and not self.dry_run:
                        manager.filter(pk=row.pk).update(**changes)
                    moved += len(changes)
                last = rows[-1].pk
        self.moved += moved
        if moved:
            self.stdout.write(f"  {model._meta.label}: {moved}")

    def _move_value(self, row, name):
        """New ciphertext, or None if there is nothing to move."""
        raw = bytes(getattr(row, name) or b"")
        if not raw:
            return None
        try:
            self.new.decrypt(raw)
            return None
        except InvalidToken:
            pass
        try:
            return self.new.encrypt(self.any_key.decrypt(raw))
        except InvalidToken:
            self.unreadable += 1
            self.stderr.write(f"  Cannot be opened: {row._meta.label} {row.pk}, {name.strip('_')}")
            return None
