"""Deleting a client's file: it runs, it is complete, and it stays private."""
import json
import os
import tempfile
from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings
from django.utils import timezone

import konote.encryption as enc_module
from apps.audit.models import AuditLog
from apps.auth_app.constants import ROLE_PROGRAM_MANAGER, ROLE_STAFF
from apps.auth_app.models import User
from apps.circles.models import Circle, CircleMembership
from apps.clients.erasure import build_data_summary
from apps.clients.models import (
    ClientAccessBlock, ClientFile, ClientProgramEnrolment, ErasureRequest,
)
from apps.groups.models import Group, GroupMembership
from apps.programs.models import Program, UserProgramRole
from apps.registration.models import RegistrationLink, RegistrationSubmission
from apps.reports.models import SecureExportLink

KEY = "ly6OqAlMm32VVf08PoPJigrLCIxGd_tW1-kfWhXxXj8="
PW = "testpass123"
NAME = "Marigold"


@override_settings(FIELD_ENCRYPTION_KEY=KEY)
class DeletionBase(TestCase):
    databases = {"default", "audit"}

    def setUp(self):
        enc_module._fernet = None
        self.addCleanup(setattr, enc_module, "_fernet", None)
        self.prog = Program.objects.create(name="Program A", status="active")
        self.other = Program.objects.create(name="Program B", status="active")
        self.pm = self._user("pm", self.prog, ROLE_PROGRAM_MANAGER)
        self.pm2 = self._user("pm2", self.prog, ROLE_PROGRAM_MANAGER)
        self.outsider = self._user("outsider", self.other, ROLE_PROGRAM_MANAGER)
        self.staff = self._user("staff", self.prog, ROLE_STAFF)
        self.admin = User.objects.create_user(username="admin", password=PW, is_admin=True)
        self.cf = self._client_file("REC-1", "finished")

    def _user(self, name, program, role):
        user = User.objects.create_user(username=name, password=PW)
        UserProgramRole.objects.create(user=user, program=program, role=role, status="active")
        return user

    def _client_file(self, record_id, enrolment="active"):
        cf = ClientFile()
        cf.first_name = NAME
        cf.last_name = "Example"
        cf.record_id = record_id
        cf.save()
        ClientProgramEnrolment.objects.create(client_file=cf, program=self.prog, status=enrolment)
        return cf

    def _request(self, status="pending", due=None, cf=None):
        cf = cf or self.cf
        return ErasureRequest.objects.create(
            client_file=cf, client_pk=cf.pk, client_record_id=cf.record_id,
            requested_by=self.pm, requested_by_display="PM", reason_category="other",
            request_reason="Test", data_summary=build_data_summary(cf),
            programs_required=[self.prog.pk], status=status, scheduled_execution_at=due,
        )

    def _due(self, **ago):
        return self._request("scheduled", timezone.now() - timedelta(**(ago or {"minutes": 1})))

    def _run(self):
        call_command("execute_pending_erasures", stdout=StringIO(), stderr=StringIO())


class ScheduledCommandTests(DeletionBase):
    def test_due_request_is_deleted_and_logged(self):
        er = self._due()
        pk = self.cf.pk
        self._run()
        er.refresh_from_db()
        self.assertFalse(ClientFile.objects.filter(pk=pk).exists())
        self.assertEqual(er.status, "approved")
        self.assertIsNotNone(er.completed_at)
        self.assertEqual(er.client_record_id, "")
        log = AuditLog.objects.using("audit").get(resource_type="client_erasure", action="delete")
        self.assertNotIn("REC-1", json.dumps(log.metadata))

    def test_not_yet_due_or_cancelled_is_kept(self):
        self._request("scheduled", timezone.now() + timedelta(hours=1))
        self._request("cancelled", timezone.now() - timedelta(hours=1))
        self._run()
        self.assertTrue(ClientFile.objects.filter(pk=self.cf.pk).exists())

    def test_failure_is_reported_and_others_still_run(self):
        bad, good_cf = self._due(), self._client_file("REC-2")
        self._request("scheduled", timezone.now() - timedelta(minutes=1), good_cf)
        from apps.clients import erasure

        real = erasure._delete_client_records

        def fail_first(client):
            if client.pk == self.cf.pk:
                raise RuntimeError("no")
            return real(client)

        with patch.object(erasure, "_delete_client_records", fail_first):
            with self.assertRaises(CommandError):
                self._run()
        bad.refresh_from_db()
        self.assertEqual(bad.status, "scheduled")
        self.assertTrue(ClientFile.objects.filter(pk=self.cf.pk).exists())
        self.assertFalse(ClientFile.objects.filter(pk=good_cf.pk).exists())

    def test_linked_records_go_too(self):
        link = RegistrationLink.objects.create(
            program=self.prog, title="Join", slug="join", created_by=self.admin)
        sub = RegistrationSubmission(
            registration_link=link, client_file=self.cf, status="approved")
        sub.first_name, sub.last_name = NAME, "Example"
        sub.save()
        group = Group.objects.create(name="Group", program=self.prog)
        GroupMembership.objects.create(group=group, client_file=self.cf)
        alone, shared = Circle(), Circle()
        for circle, name in ((alone, "Alone"), (shared, "Shared")):
            circle.name = name
            circle.save()
            CircleMembership.objects.create(circle=circle, client_file=self.cf)
        relative = CircleMembership(circle=alone)
        relative.member_name = "A relative"
        relative.save()
        CircleMembership.objects.create(circle=shared, client_file=self._client_file("REC-3"))
        fd, path = tempfile.mkstemp()
        os.close(fd)
        self.addCleanup(lambda: os.path.exists(path) and os.remove(path))
        SecureExportLink.objects.create(
            created_by=self.pm, expires_at=timezone.now() + timedelta(days=1),
            export_type="individual_client", client_count=1, recipient="self",
            filename="x.pdf", file_path=path,
            filters_json=json.dumps({"client_id": self.cf.pk}))

        self._due()
        with self.captureOnCommitCallbacks(execute=True):
            self._run()

        self.assertFalse(RegistrationSubmission.objects.exists())
        self.assertFalse(GroupMembership.objects.exists())
        self.assertEqual(list(Circle.objects.values_list("pk", flat=True)), [shared.pk])
        self.assertEqual(CircleMembership.objects.count(), 1)
        self.assertFalse(SecureExportLink.objects.exists())
        self.assertFalse(os.path.exists(path))


class RequestTests(DeletionBase):
    DATA = {
        "reason_category": "client_requested", "request_reason": "Asked.",
        "ack_permanent": "on", "ack_authorised": "on", "ack_notify": "on",
    }

    def _post(self, user):
        self.client.login(username=user, password=PW)
        return self.client.post(f"/erasure/request/{self.cf.pk}/", self.DATA)

    def test_manager_can_request_for_former_client(self):
        self.assertEqual(self._post("pm").status_code, 302)
        self.assertEqual(ErasureRequest.objects.get().erasure_tier, "full_erasure")

    def test_others_cannot_request(self):
        for user in ("outsider", "staff", "admin"):
            with self.subTest(user=user):
                self.assertEqual(self._post(user).status_code, 403)
        self.assertFalse(ErasureRequest.objects.exists())

    def test_blocked_manager_cannot_request(self):
        ClientAccessBlock.objects.create(
            user=self.pm, client_file=self.cf, reason="x", created_by=self.admin)
        self.assertEqual(self._post("pm").status_code, 403)

    def test_former_client_list(self):
        self._client_file("REC-9")  # Still enrolled, so not listed
        for user, seen in (("pm", True), ("outsider", False)):
            with self.subTest(user=user):
                self.client.login(username=user, password=PW)
                resp = self.client.get("/erasure/former/")
                self.assertEqual("REC-1" in resp.content.decode(), seen)
                self.assertNotContains(resp, "REC-9")
        self.client.login(username="pm", password=PW)
        self.assertContains(self.client.get("/erasure/former/"), 'role="menuitem" href="/erasure/"')
        self.client.login(username="staff", password=PW)
        self.assertEqual(self.client.get("/erasure/former/").status_code, 403)
        ClientAccessBlock.objects.create(
            user=self.pm, client_file=self.cf, reason="x", created_by=self.admin)
        self.client.login(username="pm", password=PW)
        self.assertNotContains(self.client.get("/erasure/former/"), "REC-1")

    def test_approval_from_unrelated_program_does_not_count(self):
        er = self._request()
        self.client.login(username="outsider", password=PW)
        self.client.post(f"/erasure/{er.pk}/approve/", {"program_id": self.other.pk})
        er.refresh_from_db()
        self.assertEqual(er.status, "pending")
        self.assertEqual(er.approvals.count(), 0)

    def test_admin_can_approve_and_cancel_when_requester_is_only_manager(self):
        UserProgramRole.objects.filter(user=self.pm2).delete()
        er = self._request()
        self.client.login(username="admin", password=PW)
        self.client.post(f"/erasure/{er.pk}/approve/", {"program_id": self.prog.pk})
        er.refresh_from_db()
        self.assertEqual(er.status, "scheduled")
        self.client.post(f"/erasure/{er.pk}/cancel-scheduled/")
        er.refresh_from_db()
        self.assertEqual(er.status, "cancelled")

    def test_admin_cannot_approve_when_another_manager_can(self):
        er = self._request()
        self.client.login(username="admin", password=PW)
        resp = self.client.post(f"/erasure/{er.pk}/approve/", {"program_id": self.prog.pk})
        self.assertEqual(resp.status_code, 403)

    def test_blocked_manager_cannot_approve(self):
        er = self._request()
        ClientAccessBlock.objects.create(
            user=self.pm2, client_file=self.cf, reason="x", created_by=self.admin)
        self.client.login(username="pm2", password=PW)
        resp = self.client.post(f"/erasure/{er.pk}/approve/", {"program_id": self.prog.pk})
        self.assertEqual(resp.status_code, 403)

    def test_retention_date_in_future_blocks_request(self):
        self.cf.retention_expires = timezone.localdate() + timedelta(days=30)
        self.cf.save()
        resp = self._post("pm")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "must be kept until")
        self.assertFalse(ErasureRequest.objects.exists())

    def test_no_second_request_while_one_is_scheduled(self):
        self._request("scheduled", timezone.now() + timedelta(hours=1))
        self._post("pm")
        self.assertEqual(ErasureRequest.objects.count(), 1)


class PrivacyTests(DeletionBase):
    def _get(self, user, er, suffix=""):
        self.client.login(username=user, password=PW)
        return self.client.get(f"/erasure/{er.pk}/{suffix}")

    def test_outsiders_cannot_open_request(self):
        er = self._request()
        for user in ("outsider", "staff"):
            with self.subTest(user=user):
                self.assertEqual(self._get(user, er).status_code, 403)

    def test_only_involved_managers_see_the_name(self):
        er = self._request()
        self.assertContains(self._get("pm2", er), NAME)
        resp = self._get("admin", er)
        self.assertEqual(resp.status_code, 200)
        self.assertNotContains(resp, NAME)
        self.assertEqual(self._get("admin", er, "receipt/").status_code, 403)

    def test_outsider_cannot_cancel_but_involved_can(self):
        er = self._request("scheduled", timezone.now() + timedelta(hours=1))
        self.cf.erasure_requested = True
        self.cf.save()
        url = f"/erasure/{er.pk}/cancel-scheduled/"
        self.client.login(username="outsider", password=PW)
        self.assertEqual(self.client.post(url).status_code, 403)
        self.client.login(username="pm2", password=PW)
        self.client.post(url)
        er.refresh_from_db()
        self.cf.refresh_from_db()
        self.assertEqual(er.status, "cancelled")
        self.assertFalse(self.cf.erasure_requested)

    def test_overdue_deletion_is_shown(self):
        er = self._due(hours=5)
        self.client.login(username="admin", password=PW)
        self.assertContains(self.client.get("/erasure/"), "Overdue")
        self.assertContains(self._get("pm2", er), "Overdue")
