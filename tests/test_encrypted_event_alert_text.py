"""Safety alerts and event text are encrypted at rest.

Covers:
- Event title/description, Alert content/status_reason and
  AlertCancellationRecommendation assessment/review_note are stored
  encrypted, not as readable text in the database.
- The old plaintext columns are gone.
- EventForm still creates and edits events correctly.
- Erasure blanks every encrypted text field.
- The data migration encrypts existing rows.
"""
import importlib
from types import SimpleNamespace

from cryptography.fernet import Fernet
from django.db import connection
from django.test import TestCase, override_settings
from django.utils import timezone

import konote.encryption as enc_module
from apps.auth_app.models import User
from apps.clients.erasure import _purge_narrative_content
from apps.clients.models import ClientFile
from apps.events.forms import EventForm
from apps.events.models import Alert, AlertCancellationRecommendation, Event
from konote.encryption import decrypt_field

TEST_KEY = Fernet.generate_key().decode()

SECRET_TITLE = "Shelter intake at 12 Example Street"
SECRET_DESC = "Partner made threats; do not share address"
SECRET_ALERT = "Do not disclose location to ex-partner"
SECRET_REASON = "Partner moved out of province"
SECRET_ASSESSMENT = "Risk lowered after court order"
SECRET_NOTE = "Agree, cancel the alert"


def _raw_row(table, columns, pk):
    """Read columns straight from the database, bypassing the model."""
    with connection.cursor() as cursor:
        cursor.execute(
            f"SELECT {', '.join(columns)} FROM {table} WHERE id = %s", [pk]
        )
        return cursor.fetchone()


def _as_bytes(value):
    if isinstance(value, memoryview):
        return bytes(value)
    if isinstance(value, str):
        return value.encode("utf-8")
    return value or b""


@override_settings(FIELD_ENCRYPTION_KEY=TEST_KEY)
class EncryptedEventAlertTextTest(TestCase):
    databases = {"default", "audit"}

    def setUp(self):
        enc_module._fernet = None
        self.user = User.objects.create_user(
            username="enc_staff", password="testpass123", display_name="Staff",
        )
        self.client_file = ClientFile()
        self.client_file.first_name = "Jane"
        self.client_file.last_name = "Doe"
        self.client_file.save()

    def tearDown(self):
        enc_module._fernet = None

    def _make_records(self):
        event = Event.objects.create(
            client_file=self.client_file,
            title=SECRET_TITLE,
            description=SECRET_DESC,
            start_timestamp=timezone.now(),
        )
        alert = Alert.objects.create(
            client_file=self.client_file, content=SECRET_ALERT, author=self.user,
        )
        alert.status_reason = SECRET_REASON
        alert.save()
        rec = AlertCancellationRecommendation.objects.create(
            alert=alert, recommended_by=self.user, assessment=SECRET_ASSESSMENT,
        )
        rec.review_note = SECRET_NOTE
        rec.save()
        return event, alert, rec

    def test_text_is_not_stored_as_plaintext(self):
        event, alert, rec = self._make_records()
        checks = [
            ("events", ["_title_encrypted", "_description_encrypted"], event.pk,
             [SECRET_TITLE, SECRET_DESC]),
            ("alerts", ["_content_encrypted", "_status_reason_encrypted"], alert.pk,
             [SECRET_ALERT, SECRET_REASON]),
            ("alert_cancellation_recommendations",
             ["_assessment_encrypted", "_review_note_encrypted"], rec.pk,
             [SECRET_ASSESSMENT, SECRET_NOTE]),
        ]
        for table, columns, pk, secrets in checks:
            row = _raw_row(table, columns, pk)
            for raw, secret in zip(row, secrets):
                raw = _as_bytes(raw)
                self.assertTrue(raw, f"{table} stored an empty value")
                self.assertNotIn(secret.encode("utf-8"), raw)
                self.assertEqual(decrypt_field(raw), secret)

    def test_properties_return_plaintext(self):
        event, alert, rec = self._make_records()
        event = Event.objects.get(pk=event.pk)
        alert = Alert.objects.get(pk=alert.pk)
        rec = AlertCancellationRecommendation.objects.get(pk=rec.pk)
        self.assertEqual(event.title, SECRET_TITLE)
        self.assertEqual(event.description, SECRET_DESC)
        self.assertEqual(alert.content, SECRET_ALERT)
        self.assertEqual(alert.status_reason, SECRET_REASON)
        self.assertEqual(rec.assessment, SECRET_ASSESSMENT)
        self.assertEqual(rec.review_note, SECRET_NOTE)
        self.assertIn(SECRET_TITLE, str(event))
        self.assertIn(SECRET_ALERT[:20], str(alert))

    def test_plaintext_columns_removed(self):
        names = {
            Event: {"title", "description"},
            Alert: {"content", "status_reason"},
            AlertCancellationRecommendation: {"assessment", "review_note"},
        }
        for model, plain in names.items():
            columns = {f.column for f in model._meta.concrete_fields}
            self.assertFalse(plain & columns, f"{model.__name__} still has {plain & columns}")

    def test_event_form_create_and_edit(self):
        form = EventForm(data={
            "title": SECRET_TITLE,
            "description": SECRET_DESC,
            "start_timestamp": "2026-03-01T10:00",
        })
        self.assertTrue(form.is_valid(), form.errors)
        event = form.save(commit=False)
        event.client_file = self.client_file
        event.save()
        event.refresh_from_db()
        self.assertEqual(event.title, SECRET_TITLE)
        self.assertEqual(event.description, SECRET_DESC)

        # Editing shows the current values, and saving updates them.
        edit_form = EventForm(instance=event)
        self.assertEqual(edit_form.initial["title"], SECRET_TITLE)
        self.assertEqual(edit_form.initial["description"], SECRET_DESC)
        edit_form = EventForm(instance=event, data={
            "title": "New title",
            "description": "",
            "start_timestamp": "2026-03-01T10:00",
        })
        self.assertTrue(edit_form.is_valid(), edit_form.errors)
        edit_form.save()
        event.refresh_from_db()
        self.assertEqual(event.title, "New title")
        self.assertEqual(event.description, "")

    def test_erasure_blanks_encrypted_text(self):
        event, alert, rec = self._make_records()
        _purge_narrative_content(self.client_file)
        event.refresh_from_db()
        alert.refresh_from_db()
        rec.refresh_from_db()
        self.assertEqual(event.title, "")
        self.assertEqual(event.description, "")
        self.assertEqual(alert.content, "")
        self.assertEqual(alert.status_reason, "")
        self.assertEqual(rec.assessment, "")
        self.assertEqual(rec.review_note, "")


@override_settings(FIELD_ENCRYPTION_KEY=TEST_KEY)
class EncryptMigrationFunctionTest(TestCase):
    """The data step of migration 0007 encrypts every existing row."""

    def setUp(self):
        enc_module._fernet = None

    def tearDown(self):
        enc_module._fernet = None

    def test_encrypt_and_reverse(self):
        migration = importlib.import_module(
            "apps.events.migrations.0007_encrypt_event_and_alert_text"
        )

        class FakeRow(SimpleNamespace):
            def save(self, update_fields=None):
                self.saved_fields = update_fields

        rows = {
            "Event": [FakeRow(title_plaintext=SECRET_TITLE, description_plaintext="")],
            "Alert": [FakeRow(content_plaintext=SECRET_ALERT, status_reason_plaintext=SECRET_REASON)],
            "AlertCancellationRecommendation": [
                FakeRow(assessment_plaintext=SECRET_ASSESSMENT, review_note_plaintext=""),
            ],
        }

        class FakeManager:
            def __init__(self, items):
                self.items = items

            def all(self):
                return self

            def iterator(self):
                return iter(self.items)

        fake_apps = SimpleNamespace(
            get_model=lambda app, name: SimpleNamespace(objects=FakeManager(rows[name])),
        )

        migration.encrypt_existing_data(fake_apps, None)
        event = rows["Event"][0]
        alert = rows["Alert"][0]
        rec = rows["AlertCancellationRecommendation"][0]
        self.assertNotIn(SECRET_TITLE.encode(), event._title_encrypted)
        self.assertEqual(decrypt_field(event._title_encrypted), SECRET_TITLE)
        self.assertEqual(event._description_encrypted, b"")
        self.assertEqual(decrypt_field(alert._content_encrypted), SECRET_ALERT)
        self.assertEqual(decrypt_field(alert._status_reason_encrypted), SECRET_REASON)
        self.assertEqual(decrypt_field(rec._assessment_encrypted), SECRET_ASSESSMENT)
        self.assertEqual(alert.saved_fields, ["_content_encrypted", "_status_reason_encrypted"])

        # Reverse puts the plaintext back.
        event.title_plaintext = ""
        migration.decrypt_existing_data(fake_apps, None)
        self.assertEqual(event.title_plaintext, SECRET_TITLE)
        self.assertEqual(alert.status_reason_plaintext, SECRET_REASON)


class RotationRegistryTest(TestCase):
    """Key rotation must cover every encrypted field, including new ones."""

    def test_registry_includes_all_encrypted_fields(self):
        from django.apps import apps
        from apps.auth_app.management.commands.rotate_encryption_key import (
            _get_encrypted_models,
        )

        registry = {m._meta.label: set(f) for m, f in _get_encrypted_models()}
        for model in apps.get_models():
            if model._meta.proxy or not model._meta.managed:
                continue
            encrypted = {
                f.name for f in model._meta.concrete_fields
                if f.name.startswith("_") and f.name.endswith("_encrypted")
            }
            missing = encrypted - registry.get(model._meta.label, set())
            self.assertFalse(missing, f"{model._meta.label} not rotated: {missing}")

        # Spot-check fields that the old hand-written list missed.
        self.assertIn("_content_encrypted", registry["events.Alert"])
        self.assertIn("_title_encrypted", registry["events.Event"])
        self.assertIn("_name_encrypted", registry["plans.PlanTarget"])
        self.assertIn("_mfa_secret_encrypted", registry["auth_app.User"])


OLD_KEY = Fernet.generate_key().decode()
NEW_KEY = Fernet.generate_key().decode()


class RotateAlertTextTest(TestCase):
    databases = {"default", "audit"}

    def tearDown(self):
        enc_module._fernet = None

    def test_rotation_re_encrypts_alert_and_event_text(self):
        from django.core.management import call_command

        with override_settings(FIELD_ENCRYPTION_KEY=OLD_KEY):
            enc_module._fernet = None
            client_file = ClientFile()
            client_file.first_name = "Jane"
            client_file.save()
            alert = Alert.objects.create(client_file=client_file, content=SECRET_ALERT)
            event = Event.objects.create(
                client_file=client_file, title=SECRET_TITLE, start_timestamp=timezone.now(),
            )

        call_command(
            "rotate_encryption_key", f"--old-key={OLD_KEY}", f"--new-key={NEW_KEY}",
            stdout=open("/dev/null", "w"), stderr=open("/dev/null", "w"),
        )

        with override_settings(FIELD_ENCRYPTION_KEY=NEW_KEY):
            enc_module._fernet = None
            self.assertEqual(Alert.objects.get(pk=alert.pk).content, SECRET_ALERT)
            self.assertEqual(Event.objects.get(pk=event.pk).title, SECRET_TITLE)
