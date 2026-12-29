"""Unsaved notes are kept on the server for their author only."""
import json
from datetime import timedelta
from io import StringIO

from django.core.management import call_command
from django.db import connection
from django.test import TestCase, override_settings
from django.utils import timezone

import konote.encryption as enc_module
from apps.audit.models import AuditLog
from apps.auth_app.constants import ROLE_RECEPTIONIST, ROLE_STAFF
from apps.auth_app.models import User
from apps.clients.models import ClientFile, ClientProgramEnrolment
from apps.notes.models import NoteDraft, ProgressNote
from apps.programs.models import Program, UserProgramRole

PW = "testpass123"


@override_settings(FIELD_ENCRYPTION_KEY="ly6OqAlMm32VVf08PoPJigrLCIxGd_tW1-kfWhXxXj8=")
class NoteDraftTests(TestCase):
    databases = {"default", "audit"}

    def setUp(self):
        enc_module._fernet = None
        self.addCleanup(setattr, enc_module, "_fernet", None)
        self.program = Program.objects.create(name="Counselling", status="active")
        self.worker = self._user("worker", ROLE_STAFF)
        self.colleague = self._user("colleague", ROLE_STAFF)
        self.cf = self._client_file(self.program)
        self.form = f"/notes/participant/{self.cf.pk}/quick/"
        self.url = f"/notes/participant/{self.cf.pk}/draft/quick/"
        self.client.login(username="worker", password=PW)

    def _user(self, name, role):
        user = User.objects.create_user(username=name, password=PW)
        UserProgramRole.objects.create(user=user, program=self.program, role=role, status="active")
        return user

    def _client_file(self, program):
        cf = ClientFile(consent_given_at=timezone.now(), consent_type="verbal")
        cf.first_name, cf.last_name = "Ann", "Example"
        cf.save()
        ClientProgramEnrolment.objects.create(client_file=cf, program=program, status="active")
        return cf

    def _keep(self, text="Private words", user=None, url=None, **data):
        return self.client.post(
            url or self.url, json.dumps({"user": (user or self.worker).pk, "data": {"notes_text": text, **data}}),
            content_type="application/json").status_code

    def test_kept_encrypted_and_given_back_to_its_author_only(self):
        self.assertEqual((self._keep(), self._keep("Private words, more")), (204, 204))
        with connection.cursor() as cursor:
            cursor.execute("SELECT data FROM note_drafts")
            rows = cursor.fetchall()
        self.assertEqual(len(rows), 1)
        self.assertNotIn(b"Private", bytes(rows[0][0]))
        self.assertEqual(self.client.get(self.form).context["draft"]["notes_text"], "Private words, more")
        self.assertContains(self.client.get("/"), "Unfinished notes")

        self.client.login(username="colleague", password=PW)
        self.assertIsNone(self.client.get(self.form).context["draft"])
        self.assertNotContains(self.client.get("/"), "Unfinished notes")

    def test_deleted_only_when_the_note_is_saved(self):
        self._keep()
        self.client.post(self.form, {"notes_text": ""})
        self.assertEqual(NoteDraft.objects.count(), 1)
        self.client.post(self.form, {
            "notes_text": "Done", "interaction_type": "session", "consent_confirmed": "on"})
        self.assertEqual((ProgressNote.objects.count(), NoteDraft.objects.count()), (1, 0))

    def test_discard(self):
        self._keep()
        self.client.post(self.url, json.dumps({"user": self.worker.pk, "data": None}), content_type="application/json")
        self.assertFalse(NoteDraft.objects.exists())

    def test_page_left_open_by_someone_else(self):
        self.client.login(username="colleague", password=PW)
        self.assertEqual(self._keep(user=self.worker), 409)
        self.assertFalse(NoteDraft.objects.exists())

    def test_signed_out_is_not_mistaken_for_saved(self):
        self.client.logout()
        self.assertEqual(self._keep(), 302)

    def test_only_for_people_who_may_write_the_note(self):
        other = self._client_file(Program.objects.create(name="Other", status="active"))
        self.assertEqual(self._keep(url=f"/notes/participant/{other.pk}/draft/quick/"), 403)
        self._user("desk", ROLE_RECEPTIONIST)
        self.client.login(username="desk", password=PW)
        self.assertEqual(self._keep(), 403)

    def test_bad_requests(self):
        for body in ("", "[]", '{"user": 1}', json.dumps({"user": self.worker.pk, "data": "text"}),
                     json.dumps({"user": self.worker.pk, "data": {"a": "x" * 200_001}})):
            with self.subTest(body=body[:30]):
                self.assertEqual(
                    self.client.post(self.url, body, content_type="application/json").status_code, 400)

    def test_access_lost_hides_the_draft(self):
        self._keep()
        ClientProgramEnrolment.objects.update(status="finished")
        self.assertNotContains(self.client.get("/"), "Unfinished notes")

    def test_old_drafts_are_not_offered_and_are_deleted(self):
        self._keep()
        NoteDraft.objects.update(updated_at=timezone.now() - timedelta(days=8))
        self.assertIsNone(self.client.get(self.form).context["draft"])
        call_command("delete_old_drafts", stdout=StringIO())
        self.assertFalse(NoteDraft.objects.exists())

    def test_drafts_do_not_fill_the_audit_log(self):
        before = AuditLog.objects.using("audit").count()
        self._keep()
        self.client.get(self.url)
        self.assertEqual(AuditLog.objects.using("audit").count(), before)

    def test_quick_note_page_asks_for_the_outcome_of_a_call(self):
        answer = {"interaction_type": "phone", "notes_text": "Called"}
        page = self.client.post(self.form, answer)
        self.assertContains(page, "Please select an outcome.")
        self.assertContains(page, 'name="outcome"')
        self.client.post(self.form, {**answer, "outcome": "reached"})
        self.assertEqual(ProgressNote.objects.count(), 1)
