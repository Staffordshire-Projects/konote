"""The audit log says whose files each page showed."""
from django.test import TestCase, override_settings

import konote.encryption as enc_module
from apps.audit.models import AuditLog
from apps.auth_app.constants import ROLE_STAFF
from apps.auth_app.models import User
from apps.clients.models import ClientFile, ClientProgramEnrolment
from apps.groups.models import Group, GroupMembership
from apps.notes.models import ProgressNote
from apps.programs.models import Program, UserProgramRole

PW = "testpass123"


@override_settings(FIELD_ENCRYPTION_KEY="ly6OqAlMm32VVf08PoPJigrLCIxGd_tW1-kfWhXxXj8=")
class ViewedClientsLogTests(TestCase):
    databases = {"default", "audit"}

    def setUp(self):
        enc_module._fernet = None
        self.addCleanup(setattr, enc_module, "_fernet", None)
        self.program = Program.objects.create(name="Counselling", status="active")
        self.staff = User.objects.create_user(username="staff", password=PW)
        UserProgramRole.objects.create(
            user=self.staff, program=self.program, role=ROLE_STAFF, status="active")
        self.ann, self.bea = self._client("Ann", "R-1"), self._client("Bea", "R-2")
        self.note = ProgressNote(
            client_file=self.ann, author=self.staff, author_program=self.program)
        self.note.notes_text = "Talked"
        self.note.save()
        self.group = Group.objects.create(name="Tuesday", program=self.program)
        GroupMembership.objects.create(group=self.group, client_file=self.bea)
        self.client.login(username="staff", password=PW)

    def _client(self, name, record_id):
        cf = ClientFile(record_id=record_id)
        cf.first_name, cf.last_name = name, "Example"
        cf.save()
        ClientProgramEnrolment.objects.create(
            client_file=cf, program=self.program, status="active")
        return cf

    def _shown_by(self, url):
        last = AuditLog.objects.using("audit").order_by("-pk").values_list("pk", flat=True).first() or 0
        self.assertEqual(self.client.get(url).status_code, 200, url)
        ids = set()
        for entry in AuditLog.objects.using("audit").filter(pk__gt=last, action="view"):
            self.assertEqual(entry.metadata["path"], url.split("?")[0])
            ids |= {int(i) for i in entry.clients_shown.split(", ") if i}
        return ids

    def test_pages_about_one_client(self):
        for url in (
            f"/participants/{self.ann.pk}/", f"/notes/{self.note.pk}/",
            f"/notes/participant/{self.ann.pk}/", f"/plans/participant/{self.ann.pk}/",
            f"/events/participant/{self.ann.pk}/",
        ):
            with self.subTest(url=url):
                self.assertEqual(self._shown_by(url), {self.ann.pk})

    def test_lists_and_groups(self):
        both = {self.ann.pk, self.bea.pk}
        self.assertEqual(self._shown_by("/participants/"), both)
        self.assertEqual(self._shown_by(f"/groups/{self.group.pk}/"), {self.bea.pk})

    def test_search_records_results_not_everyone_searched_or_the_words(self):
        self.assertEqual(self._shown_by("/participants/search/?q=ann"), {self.ann.pk})
        entry = AuditLog.objects.using("audit").filter(action="view").latest("pk")
        self.assertNotIn("ann", str(entry.metadata))

    def test_page_without_clients_is_not_logged(self):
        before = AuditLog.objects.using("audit").filter(action="view").count()
        self.client.get("/help/")
        self.assertEqual(AuditLog.objects.using("audit").filter(action="view").count(), before)

    def test_administrator_can_find_who_saw_a_file(self):
        self.client.get("/participants/")
        self.client.get(f"/participants/{self.ann.pk}/")
        User.objects.create_user(username="admin", password=PW, is_admin=True)
        self.client.login(username="admin", password=PW)
        for typed, count in (("r-1", 2), (str(self.bea.pk), 1), ("nobody", 0)):
            with self.subTest(typed=typed):
                page = self.client.get("/manage/audit/", {"client": typed, "action": "view"}).context["page"]
                self.assertEqual(len(page.object_list), count)
        csv = self.client.get("/manage/audit/export/", {"client": "R-1"}).content.decode()
        self.assertIn(f"/participants/{self.ann.pk}/", csv)

    def test_refused_file_is_logged_from_any_part(self):
        other = Program.objects.create(name="Other", status="active")
        stranger = ClientFile(record_id="R-9")
        stranger.first_name = "Cy"
        stranger.save()
        ClientProgramEnrolment.objects.create(client_file=stranger, program=other, status="active")
        for url in (f"/participants/{stranger.pk}/", f"/plans/participant/{stranger.pk}/"):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 403)
                entry = AuditLog.objects.using("audit").filter(action="access_denied").latest("pk")
                self.assertEqual(entry.clients_shown, str(stranger.pk))

    def test_list_with_a_confidential_client_is_marked(self):
        self.program.is_confidential = True
        self.program.save()
        self._shown_by("/participants/")
        entry = AuditLog.objects.using("audit").filter(action="view").latest("pk")
        self.assertTrue(entry.is_confidential_context)
