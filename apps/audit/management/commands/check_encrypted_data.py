"""Startup check: does FIELD_ENCRYPTION_KEY open the data in this database?

Fails when most of a sample cannot be opened, because KoNote would then add new
records under the wrong key. A few unreadable values do not lock everyone out:
they are reported, and ``security_audit`` lists them.
"""
import logging

from django.core.management.base import BaseCommand, CommandError

from konote.encryption import DecryptionError, decrypt_field
from konote.fields import encrypted_fields, raw_encrypted_values

SAMPLE = 100


class Command(BaseCommand):
    help = "Check that the encryption key opens the data in this database."

    def handle(self, *args, **options):
        # One line for the whole check, not one for each value
        logger = logging.getLogger("konote.encryption")
        logger.disabled = True
        try:
            checked, unreadable = self._sample()
        finally:
            logger.disabled = False
        self._report(checked, unreadable)

    def _sample(self):
        checked = unreadable = 0
        with raw_encrypted_values():
            for model, names in encrypted_fields():
                if model._meta.app_label == "tenants":
                    continue
                rows = {}
                for order in ("pk", "-pk"):  # oldest and newest
                    rows.update({r.pk: r for r in model._base_manager.order_by(order)[:SAMPLE]})
                for row in rows.values():
                    for name in names:
                        raw = getattr(row, name)
                        if not raw:
                            continue
                        checked += 1
                        try:
                            decrypt_field(bytes(raw))
                        except DecryptionError:
                            unreadable += 1
        return checked, unreadable

    def _report(self, checked, unreadable):
        if not checked:
            self.stdout.write("No encrypted data yet.")
        elif not unreadable:
            self.stdout.write(f"OK: {checked} encrypted values checked.")
        elif unreadable * 2 > checked:
            raise CommandError(
                f"{unreadable} of {checked} encrypted values cannot be opened. "
                "FIELD_ENCRYPTION_KEY is not the key this data was saved with."
            )
        else:
            self.stderr.write(self.style.WARNING(
                f"WARNING: {unreadable} of {checked} encrypted values cannot be opened. "
                "Staff see [DECRYPTION ERROR] in their place. Run "
                "'python manage.py security_audit' to find them."
            ))
