"""Blocking a worker from a client's file (apps/clients/access_blocks.py)."""
from datetime import timedelta

from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from apps.admin_settings.models import FeatureToggle
from apps.audit.models import AuditLog
from apps.auth_app.models import User
from apps.clients.access_blocks import find_client_by_code
from apps.clients.erasure import is_deadlocked
from apps.clients.merge import execute_merge
from apps.clients.models import (
    ClientAccessBlock,
    ClientFile,
    ClientProgramEnrolment,
    ErasureRequest,
)
from apps.notes.models import ProgressNote
from apps.programs.models import Program, UserProgramRole
from apps.registration.models import RegistrationLink, RegistrationSubmission
from apps.reports.models import SecureExportLink
from apps.reports.session_report import generate_session_report
from apps.surveys.models import Survey, SurveyResponse

PW = "testpass123"


class BlockBase(TestCase):
    databases = {"default", "audit"}

    def setUp(self):
        cache.clear()
        self.program = Program.objects.create(name="Housing")
        self.other_program = Program.objects.create(name="Youth")
        self.worker = self._user("worker", "staff")
        self.pm = self._user("pm", "program_manager")
        self.pm2 = self._user("pm2", "program_manager")
        self.desk = self._user("desk", "receptionist")
        self.executive = self._user("executive", "executive")
        self.outsider = self._user("outsider", "program_manager", self.other_program)
        self.admin = self._user("admin", admin=True)
        self.admin_pm = self._user("adminpm", "program_manager", admin=True)
        self.person = self._person("Zorblatt", "Quixley", "ZQ-77")
        self.url = f"/participants/{self.person.pk}/blocked-workers/"

    def _user(self, name, role=None, program=None, admin=False, demo=False):
        user = User.objects.create_user(
            username=name, password=PW, display_name=f"{name.title()} Name", is_demo=demo,
        )
        if admin:
            user.is_admin = True
            user.save()
        if role:
            UserProgramRole.objects.create(user=user, program=program or self.program, role=role)
        return user

    def _person(self, first, last, record_id, demo=False):
        person = ClientFile(
            first_name=first, last_name=last, record_id=record_id, status="active", is_demo=demo)
        person.birth_date = "1990-01-01"
        person.phone = "613-555-0199"
        person.save()
        ClientProgramEnrolment.objects.create(
            client_file=person, program=self.program, status="active")
        return person

    def _block(self, user, person=None, **extra):
        return ClientAccessBlock.objects.create(
            user=user, client_file=person or self.person, reason="Private reason",
            created_by=self.pm2, **extra)

    def _get(self, user, url):
        self.client.force_login(user)
        return self.client.get(url)

    def _post(self, user, url, data):
        self.client.force_login(user)
        return self.client.post(url, data)


class ManagerPageTest(BlockBase):
    def test_only_managers_of_the_program_may_open_it(self):
        for user, status in (
            (self.pm, 200), (self.admin_pm, 200), (self.worker, 403), (self.desk, 403),
            (self.executive, 302), (self.outsider, 403), (self.admin, 403),
        ):
            with self.subTest(user=user.username):
                self.assertEqual(self._get(user, self.url).status_code, status)

    def test_link_is_only_shown_to_managers(self):
        info = f"/participants/{self.person.pk}/?tab=info"
        self.assertContains(self._get(self.pm, info), self.url)
        for user in (self.worker, self.desk):
            with self.subTest(user=user.username):
                self.assertNotContains(self._get(user, info), "blocked-workers")

    def test_block_closes_the_file_and_is_logged_without_the_reason(self):
        file_url = f"/participants/{self.person.pk}/"
        self.assertEqual(self._get(self.worker, file_url).status_code, 200)
        resp = self._post(self.pm, self.url, {"worker": self.worker.pk, "reason": "They are cousins"})
        self.assertRedirects(resp, self.url)
        self.assertContains(self.client.get(self.url), "They are cousins")
        self.assertEqual(self._get(self.worker, file_url).status_code, 403)

        block = ClientAccessBlock.objects.get()
        self.assertEqual((block.user, block.created_by), (self.worker, self.pm))
        entry = AuditLog.objects.using("audit").get(resource_type="client_access_block")
        self.assertEqual((entry.action, entry.resource_id), ("create", block.pk))
        self.assertEqual(entry.new_values["blocked_user_id"], self.worker.pk)
        self.assertEqual(entry.new_values["client_id"], self.person.pk)
        self.assertNotIn("cousins", str(AuditLog.objects.using("audit").values()))

    def test_reason_and_worker_are_required(self):
        for data in ({"worker": self.worker.pk, "reason": " "}, {"worker": "", "reason": "x"}):
            self.assertEqual(self._post(self.pm, self.url, data).status_code, 200)
        self.assertFalse(ClientAccessBlock.objects.exists())

    def test_demo_blocked_and_inactive_workers_are_not_offered(self):
        demo = self._user("demo", "staff", demo=True)
        gone = self._user("gone", "staff")
        gone.is_active = False
        gone.save()
        self._block(self.worker)
        for user in (demo, gone, self.worker):
            with self.subTest(user=user.username):
                resp = self._post(self.pm, self.url, {"worker": user.pk, "reason": "x"})
                self.assertEqual(resp.status_code, 200)
        self.assertEqual(ClientAccessBlock.objects.count(), 1)

    def test_manager_can_block_themselves_but_not_undo_it(self):
        resp = self._post(self.pm, self.url, {"worker": self.pm.pk, "reason": "Neighbour"})
        self.assertRedirects(resp, "/participants/")
        block = ClientAccessBlock.objects.get()
        self.assertEqual(self.client.get(self.url).status_code, 403)
        resp = self.client.post(f"{self.url}{block.pk}/lift/", {"reason": "x"})
        self.assertEqual(resp.status_code, 403)
        block.refresh_from_db()
        self.assertTrue(block.is_active)

    def test_lift_keeps_the_history_and_a_new_block_can_follow(self):
        block = self._block(self.worker)
        lift = f"{self.url}{block.pk}/lift/"
        self.assertEqual(self._post(self.worker, lift, {"reason": "x"}).status_code, 403)
        self.assertEqual(self._post(self.outsider, lift, {"reason": "x"}).status_code, 403)
        self.assertEqual(self._post(self.pm, lift, {"reason": ""}).status_code, 200)
        self.assertTrue(ClientAccessBlock.objects.get().is_active)

        self.assertRedirects(self._post(self.pm, lift, {"reason": "Moved away"}), self.url)
        block.refresh_from_db()
        self.assertFalse(block.is_active)
        self.assertEqual((block.ended_by, block.end_reason), (self.pm, "Moved away"))
        self.assertIsNotNone(block.ended_at)
        self.assertContains(self.client.get(self.url), "Moved away")
        self.assertTrue(AuditLog.objects.using("audit").filter(
            resource_type="client_access_block", action="update", resource_id=block.pk).exists())
        self.assertEqual(self._get(self.worker, f"/participants/{self.person.pk}/").status_code, 200)

        self._post(self.pm, self.url, {"worker": self.worker.pk, "reason": "Again"})
        self.assertEqual(ClientAccessBlock.objects.filter(user=self.worker).count(), 2)
        self.assertEqual(self._get(self.worker, f"/participants/{self.person.pk}/").status_code, 403)

    def test_block_from_another_file_cannot_be_lifted_here(self):
        other = self._person("Someone", "Else", "SE-1")
        block = self._block(self.worker, other)
        resp = self._post(self.pm, f"{self.url}{block.pk}/lift/", {"reason": "x"})
        self.assertEqual(resp.status_code, 404)

    def test_warnings_for_main_worker_and_administrator(self):
        enrolment = ClientProgramEnrolment.objects.get(client_file=self.person)
        enrolment.primary_worker = self.worker
        enrolment.save()
        self._post(self.pm, self.url, {"worker": self.worker.pk, "reason": "x"})
        self.assertContains(self.client.get(self.url), "still named as the main worker")
        self._post(self.pm, self.url, {"worker": self.admin.pk, "reason": "x"})
        self.assertContains(self.client.get(self.url), "is an administrator")


class AdminPageTest(BlockBase):
    url_admin = "/admin/blocked-workers/"

    def test_administrators_only(self):
        for user, status in ((self.admin, 200), (self.pm, 403), (self.worker, 403)):
            with self.subTest(user=user.username):
                self.assertEqual(self._get(user, self.url_admin).status_code, status)

    def test_shows_record_id_but_no_name_or_reason(self):
        block = self._block(self.worker)
        for url in (self.url_admin, f"{self.url_admin}{block.pk}/lift/"):
            resp = self._get(self.admin, url)
            self.assertContains(resp, "ZQ-77")
            self.assertContains(resp, "Lift the block on Worker Name")
            for private in ("Zorblatt", "Quixley", "Private reason"):
                self.assertNotContains(resp, private)

    def test_block_and_lift_by_record_id(self):
        resp = self._post(self.admin, self.url_admin, {
            "record_id": "zq-77", "worker": self.pm.pk, "reason": "Conflict"})
        self.assertRedirects(resp, self.url_admin)
        block = ClientAccessBlock.objects.get()
        self.assertEqual((block.user, block.client_file), (self.pm, self.person))
        self.assertEqual(self._get(self.pm, self.url).status_code, 403)
        self._post(self.admin, f"{self.url_admin}{block.pk}/lift/", {"reason": "Resolved"})
        block.refresh_from_db()
        self.assertFalse(block.is_active)

    def test_already_blocked_is_not_an_error_page(self):
        self._block(self.worker)
        resp = self._post(self.admin, self.url_admin, {
            "record_id": "ZQ-77", "worker": self.worker.pk, "reason": "x"})
        self.assertRedirects(resp, self.url_admin)
        self.assertEqual(ClientAccessBlock.objects.count(), 1)

    def test_blocked_administrator_cannot_see_or_lift_it(self):
        mine = self._block(self.admin)
        theirs = self._block(self.worker)
        self.assertNotContains(self._get(self.admin, self.url_admin), "ZQ-77")
        for block in (mine, theirs):
            resp = self.client.post(f"{self.url_admin}{block.pk}/lift/", {"reason": "x"})
            self.assertEqual(resp.status_code, 404)
        resp = self.client.post(self.url_admin, {
            "record_id": "ZQ-77", "worker": self.pm.pk, "reason": "x"})
        self.assertContains(resp, "There is no single file with this record ID.")

    def test_find_by_code(self):
        self.assertEqual(find_client_by_code(self.admin, f"#{self.person.pk}"), self.person)
        self._person("Twin", "Code", "ZQ-77")
        demo = self._person("Demo", "Person", "DEMO-1", demo=True)
        for code in ("ZQ-77", "", "#", "NOPE", str(self.person.pk), demo.record_id):
            with self.subTest(code=code):
                self.assertIsNone(find_client_by_code(self.admin, code))


class BlockHoldsEverywhereTest(BlockBase):
    """Pages outside /participants/<id>/ that could still show the person."""

    def test_duplicate_check(self):
        url = "/participants/check-duplicate/?first_name=Zorblatt&birth_date=1990-01-01"
        link = f"/participants/{self.person.pk}/"
        self.assertContains(self._get(self.worker, url), link)
        self._block(self.worker)
        self.assertNotContains(self._get(self.worker, url), link)

    def test_merge_pages(self):
        twin = self._person("Zorbette", "Double", "ZQ-78")
        compare = f"/merge/{self.person.pk}/{twin.pk}/"
        self.assertContains(self._get(self.admin, "/merge/"), "Quixley")
        self.assertEqual(self._get(self.admin, compare).status_code, 200)
        self._block(self.admin)
        self.assertNotContains(self._get(self.admin, "/merge/"), "Quixley")
        self.assertEqual(self._get(self.admin, compare).status_code, 404)

    def test_merging_two_files_keeps_every_block(self):
        twin = self._person("Zorbette", "Double", "ZQ-78")
        self._block(self.worker, twin)
        self._block(self.pm, twin)
        self._block(self.pm, self.person)
        self._block(self.desk, twin, is_active=False)
        execute_merge(self.person, twin, {}, {}, self.admin, "")
        active = ClientAccessBlock.objects.filter(client_file=self.person, is_active=True)
        self.assertEqual(set(active.values_list("user", flat=True)), {self.worker.pk, self.pm.pk})
        self.assertEqual(self._get(self.worker, f"/participants/{self.person.pk}/").status_code, 403)

    def test_erasure_requests(self):
        er = ErasureRequest.objects.create(
            client_file=self.person, client_pk=self.person.pk, client_record_id="ZQ-77",
            requested_by=self.pm, requested_by_display="pm", reason_category="other",
            programs_required=[self.program.pk], data_summary={})
        for user in (self.pm2, self.admin):
            self.assertContains(self._get(user, "/erasure/"), "ZQ-77")
            self._block(user)
            for url in ("/erasure/", "/erasure/history/"):
                self.assertNotContains(self._get(user, url), "ZQ-77")
            self.assertEqual(self.client.get(f"/erasure/{er.pk}/").status_code, 403)
        for action in ("reject", "cancel", "cancel-scheduled"):
            resp = self._post(self.pm2, f"/erasure/{er.pk}/{action}/", {"review_notes": "x"})
            self.assertIn(resp.status_code, (403, 404), action)
        er.refresh_from_db()
        self.assertEqual(er.status, "pending")

    def test_erasure_does_not_wait_for_a_blocked_manager(self):
        er = ErasureRequest.objects.create(
            client_file=self.person, client_pk=self.person.pk, client_record_id="ZQ-77",
            requested_by=self.pm, requested_by_display="pm", reason_category="other",
            programs_required=[self.program.pk], data_summary={})
        self._block(self.pm2)
        self.assertFalse(is_deadlocked(er))  # adminpm can still approve
        self._block(self.admin_pm)
        self.assertTrue(is_deadlocked(er))

    def test_survey_answers(self):
        FeatureToggle.objects.update_or_create(
            feature_key="surveys", defaults={"is_enabled": True})
        survey = Survey.objects.create(name="Check-in", status="active", created_by=self.admin)
        response = SurveyResponse.objects.create(
            survey=survey, client_file=self.person, channel="staff_entered")
        anonymous = SurveyResponse.objects.create(survey=survey, channel="link")
        listing = f"/manage/surveys/{survey.pk}/"
        detail = f"{listing}responses/{response.pk}/"
        self.assertEqual(self._get(self.pm, detail).status_code, 200)
        self._block(self.pm)
        self.assertEqual(self._get(self.pm, detail).status_code, 404)
        resp = self.client.get(listing)
        self.assertNotContains(resp, detail)
        self.assertContains(resp, f"responses/{anonymous.pk}/")

    def test_registration_submissions(self):
        link = RegistrationLink.objects.create(
            program=self.program, title="Join", created_by=self.admin)

        def submission(**extra):
            sub = RegistrationSubmission(registration_link=link, **extra)
            sub.first_name, sub.last_name = "Zorblatt", "Quixley"
            sub.save()
            return sub

        done = submission(status="approved", client_file=self.person)
        waiting = submission(status="pending")
        detail = f"/manage/submissions/{done.pk}/"
        # Both pages crashed once a submission was linked to a file
        self.assertContains(self._get(self.pm, "/manage/submissions/"), detail)
        self.assertContains(self.client.get(detail), f"/participants/{self.person.pk}/")
        pending = self.client.get(f"/manage/submissions/{waiting.pk}/")
        self.assertContains(pending, f"/participants/{self.person.pk}/")

        self._block(self.pm)
        self.assertNotContains(self._get(self.pm, "/manage/submissions/"), detail)
        self.assertEqual(self.client.get(detail).status_code, 404)
        pending = self.client.get(f"/manage/submissions/{waiting.pk}/")
        self.assertNotContains(pending, f"/participants/{self.person.pk}/")
        self.client.post(
            f"/manage/submissions/{waiting.pk}/merge/", {"client_id": self.person.pk})
        waiting.refresh_from_db()
        self.assertEqual(waiting.status, "pending")

    def test_session_report_counts_but_does_not_name(self):
        ProgressNote.objects.create(
            client_file=self.person, author=self.worker, author_program=self.program,
            note_type="quick", interaction_type="session", duration_minutes=60)
        self._block(self.pm)
        today = timezone.localdate()
        args = (self.program, today - timedelta(days=1), today + timedelta(days=1))
        self.assertEqual(len(generate_session_report(*args, user=self.pm2)["sessions"]), 1)
        report = generate_session_report(*args, user=self.pm)
        self.assertEqual((report["sessions"], report["participants"]), ([], []))
        self.assertEqual(report["summary"]["total_sessions"], 1)

    def test_files_made_before_the_block(self):
        def link(kind, filters):
            return SecureExportLink.objects.create(
                created_by=self.pm, expires_at=timezone.now() + timedelta(hours=24),
                export_type=kind, filters_json=filters, client_count=1, recipient="x",
                contains_pii=True, file_path="/nonexistent/x.csv")

        about = link("individual_client", f'{{"client_id": {self.person.pk}}}')
        about_other = link("individual_client", '{"client_id": 999999}')
        many = link("metrics", "{}")
        block = self._block(self.pm)
        after = link("metrics", "{}")
        self.client.force_login(self.pm)
        for item, status in ((about, 403), (about_other, 200), (many, 403), (after, 200)):
            with self.subTest(kind=item.export_type, status=status):
                url = f"/reports/download/{item.pk}/"
                self.assertEqual(self.client.get(url).status_code, status)
        block.is_active = False
        block.save()
        self.assertEqual(self.client.get(f"/reports/download/{about.pk}/").status_code, 200)

    def test_opening_a_link_does_not_remove_a_role(self):
        role = UserProgramRole.objects.get(user=self.worker)
        url = f"/programs/{self.program.pk}/roles/{role.pk}/remove/"
        self.assertEqual(self._get(self.admin, url).status_code, 405)
        role.refresh_from_db()
        self.assertEqual(role.status, "active")
        self.assertEqual(self._post(self.admin, url, {}).status_code, 200)
        role.refresh_from_db()
        self.assertEqual(role.status, "removed")

    def test_program_activity_log(self):
        # What a manager opens and changes in the file is logged
        self._post(self.pm2, self.url, {"worker": self.pm.pk, "reason": "x"})
        path = f"/participants/{self.person.pk}/blocked-workers/"
        log = f"/audit/program/{self.program.pk}/"
        entries = self._get(self.pm2, log).context["page"].object_list
        self.assertIn(path, [e.metadata.get("path") for e in entries])
        for url in (log, "/manage/audit/"):
            entries = self._get(self.pm, url).context["page"].object_list
            self.assertNotIn(self.person.pk, [
                e.resource_id for e in entries if e.resource_type == "participants"])
