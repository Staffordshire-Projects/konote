"""Text typed about people is encrypted in the database and still easy to use."""
import importlib
import pickle
from io import StringIO
from unittest.mock import patch

from cryptography.fernet import Fernet
from django.apps import apps as django_apps
from django.core.exceptions import FieldError
from django.core.management import call_command
from django.db import connection, models
from django.test import TestCase, override_settings

import konote.encryption as enc_module
from apps.clients.models import (
    ClientDetailValue, ClientFile, CustomFieldDefinition, CustomFieldGroup,
)
from konote.fields import EncryptedFieldMixin, raw_encrypted_values

KEY, OTHER = Fernet.generate_key().decode(), Fernet.generate_key().decode()
SECRET = "Left because of illness"


def use_key(test, key):
    override = override_settings(FIELD_ENCRYPTION_KEY=key)
    override.enable()
    enc_module._fernet = None
    test.addCleanup(setattr, enc_module, "_fernet", None)
    test.addCleanup(override.disable)


class EncryptedFieldTests(TestCase):
    databases = {"default", "audit"}

    def setUp(self):
        use_key(self, KEY)
        self.cf = ClientFile.objects.create(status_reason=SECRET)

    def _stored(self, table="client_files", column="status_reason", pk=None):
        with connection.cursor() as cur:
            cur.execute(f"SELECT {column} FROM {table} WHERE id = %s", [pk or self.cf.pk])
            return bytes(cur.fetchone()[0])

    def test_column_is_ciphertext_and_attribute_is_text(self):
        self.assertNotIn(b"illness", self._stored())
        self.cf.refresh_from_db()
        self.assertEqual(self.cf.status_reason, SECRET)

    def test_update_and_bulk_update(self):
        ClientFile.objects.filter(pk=self.cf.pk).update(status_reason="Moved")
        self.assertNotIn(b"Moved", self._stored())
        self.cf.refresh_from_db()
        self.assertEqual(self.cf.status_reason, "Moved")
        self.cf.status_reason = "Returned"
        ClientFile.objects.bulk_update([self.cf], ["status_reason"])
        self.assertNotIn(b"Returned", self._stored())
        self.assertEqual(
            ClientFile.objects.values_list("status_reason", flat=True).get(), "Returned")

    def test_only_empty_can_be_searched(self):
        self.assertEqual(ClientFile.objects.filter(status_reason="").count(), 0)
        self.assertEqual(ClientFile.objects.exclude(status_reason="").count(), 1)
        for lookup in ({"status_reason": SECRET}, {"status_reason__icontains": "ill"}):
            with self.subTest(lookup=lookup), self.assertRaises(FieldError):
                list(ClientFile.objects.filter(**lookup))

    def test_unreadable_text_is_not_overwritten(self):
        before = self._stored()
        use_key(self, OTHER)
        self.cf.refresh_from_db()
        self.assertEqual(self.cf.status_reason, "[DECRYPTION ERROR]")
        for submitted in ("[DECRYPTION ERROR]", ""):  # what a form sends back
            self.cf.status_reason = submitted
            self.cf.save()
        self.assertEqual(self._stored(), before)
        self.assertEqual(pickle.loads(pickle.dumps(self.cf.status_reason)).ciphertext, before)

    def test_every_answer_is_encrypted(self):
        group = CustomFieldGroup.objects.create(title="Intake")
        for sensitive in (True, False):
            field = CustomFieldDefinition.objects.create(
                group=group, name=f"Reason {sensitive}", is_sensitive=sensitive)
            answer = ClientDetailValue(client_file=self.cf, field_def=field)
            answer.set_value("Drinking")
            answer.save()
            with self.subTest(sensitive=sensitive):
                self.assertNotIn(b"Drinking", self._stored("client_detail_values", "value", answer.pk))
                answer.refresh_from_db()
                self.assertEqual(answer.get_value(), "Drinking")

    def test_key_change_covers_these_fields(self):
        use_key(self, f"{OTHER},{KEY}")
        with patch("apps.auth_app.management.commands.rotate_encryption_key.PAUSE", 0):
            call_command("rotate_encryption_key", stdout=StringIO())
        use_key(self, OTHER)
        self.cf.refresh_from_db()
        self.assertEqual(self.cf.status_reason, SECRET)

    def test_key_change_finds_every_encrypted_column(self):
        from konote.fields import encrypted_fields

        found = {(m, n) for m, names in encrypted_fields() for n in names}
        expected = {
            (m, f.name) for m in django_apps.get_models() for f in m._meta.concrete_fields
            if m._meta.managed and not m._meta.proxy and (
                isinstance(f, EncryptedFieldMixin)
                or (isinstance(f, models.BinaryField) and "encrypted" in f.name)
            )
        }
        self.assertEqual(expected - found, set())


class CopyStepTests(TestCase):
    """The step that carries existing text into the encrypted columns."""

    def test_answers_encrypted_earlier_are_moved_as_they_are(self):
        use_key(self, KEY)
        migration = importlib.import_module("apps.clients.migrations.0045_encrypt_free_text")
        cf = ClientFile.objects.create()
        field = CustomFieldDefinition.objects.create(
            group=CustomFieldGroup.objects.create(title="G"), name="F", is_sensitive=True)
        answer = ClientDetailValue.objects.create(client_file=cf, field_def=field)
        cipher = enc_module.encrypt_field("Yes")
        answer.value = cipher
        answer.save()
        with raw_encrypted_values():
            self.assertEqual(ClientDetailValue.objects.get().value, cipher)
        self.assertEqual(ClientDetailValue.objects.get().value, "Yes")
        self.assertTrue(migration.FIELDS)
