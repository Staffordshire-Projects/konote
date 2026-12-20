"""Regression tests for the medium and lower-urgency security review fixes
(December 2026). See SECURITY.md for the behaviour each test protects.
"""
import base64
import hashlib
import hmac
import logging
import os
import re
import shutil
import struct
import tempfile
import time
import uuid
from datetime import timedelta
from unittest import mock

from cryptography.fernet import Fernet
from django.core.cache import cache
from django.http import HttpResponse
from django.test import RequestFactory, TestCase, override_settings
from django.utils import timezone

import konote.encryption as enc_module
from apps.admin_settings.models import FeatureToggle
from apps.auth_app.constants import ROLE_PROGRAM_MANAGER, ROLE_STAFF
from apps.auth_app.models import User
from apps.clients.models import ClientFile, ClientProgramEnrolment
from apps.programs.models import Program, UserProgramRole

TEST_KEY = Fernet.generate_key().decode()


class _Base(TestCase):
    databases = {"default", "audit"}

    def setUp(self):
        enc_module._fernet = None
        cache.clear()

    def tearDown(self):
        enc_module._fernet = None
        cache.clear()


def _totp_now(secret):
    padded = secret + "=" * (-len(secret) % 8)
    key = base64.b32decode(padded, casefold=True)
    counter = int(time.time()) // 30
    h = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    o = h[-1] & 0x0F
    return str((struct.unpack(">I", h[o:o + 4])[0] & 0x7FFFFFFF) % 1000000).zfill(6)


# ---------------------------------------------------------------------------
# Item 8 — exports: individual rows only for programs the person manages
# ---------------------------------------------------------------------------

@override_settings(FIELD_ENCRYPTION_KEY=TEST_KEY, ELEVATED_EXPORT_DELAY_MINUTES=0, RATELIMIT_ENABLE=False)
class ExportScopeTest(_Base):

    def setUp(self):
        super().setUp()
        from apps.notes.models import MetricValue, ProgressNote, ProgressNoteTarget
        from apps.plans.models import MetricDefinition, PlanSection, PlanTarget, PlanTargetMetric

        enc_module._fernet = Fernet(TEST_KEY)
        self.export_dir = tempfile.mkdtemp()
        self.program_a = Program.objects.create(name="Program A", status="active")
        self.program_b = Program.objects.create(name="Program B", status="active")
        self.admin = User.objects.create_user(
            username="admin_pm", password="testpass123", is_admin=True,
        )
        UserProgramRole.objects.create(user=self.admin, program=self.program_a, role=ROLE_PROGRAM_MANAGER)

        self.metric = MetricDefinition.objects.create(
            name="Score", definition="d", category="custom", is_enabled=True, status="active",
        )
        client = ClientFile.objects.create(record_id="PROGB-001", status="active", is_demo=False)
        client.first_name = "Bea"
        client.save()
        ClientProgramEnrolment.objects.create(client_file=client, program=self.program_b, status="active")
        note = ProgressNote.objects.create(client_file=client, note_type="quick", author=self.admin)
        section = PlanSection.objects.create(client_file=client, name="S", status="default")
        target = PlanTarget.objects.create(plan_section=section, client_file=client, name="T", status="default")
        PlanTargetMetric.objects.create(plan_target=target, metric_def=self.metric)
        pnt = ProgressNoteTarget.objects.create(progress_note=note, plan_target=target)
        MetricValue.objects.create(progress_note_target=pnt, metric_def=self.metric, value="5")

    def tearDown(self):
        shutil.rmtree(self.export_dir, ignore_errors=True)
        super().tearDown()

    def test_admin_who_manages_a_cannot_get_rows_for_b(self):
        from apps.reports.models import SecureExportLink

        with self.settings(SECURE_EXPORT_DIR=self.export_dir):
            self.client.login(username="admin_pm", password="testpass123")
            resp = self.client.post("/reports/export/", {
                "program": self.program_b.pk,
                "metrics": [self.metric.pk],
                "fiscal_year": "",
                "date_from": "2020-01-01",
                "date_to": "2030-12-31",
                "format": "csv",
                "recipient": "self",
                "recipient_reason": "Test export",
            })
            self.assertEqual(resp.status_code, 200)
            link = SecureExportLink.objects.latest("created_at")
            self.assertFalse(link.contains_pii)
            download = self.client.get(f"/reports/download/{link.id}/")
            content = b"".join(download.streaming_content).decode() if hasattr(download, "streaming_content") else download.content.decode()
            self.assertNotIn("PROGB-001", content)


# ---------------------------------------------------------------------------
# Item 17 — exports with client names go to their creator only
# ---------------------------------------------------------------------------

@override_settings(FIELD_ENCRYPTION_KEY=TEST_KEY, RATELIMIT_ENABLE=False)
class ExportDownloadTest(_Base):

    def setUp(self):
        super().setUp()
        self.export_dir = tempfile.mkdtemp()
        program = Program.objects.create(name="P", status="active")
        self.pm = User.objects.create_user(username="pm", password="testpass123")
        UserProgramRole.objects.create(user=self.pm, program=program, role=ROLE_PROGRAM_MANAGER)
        self.admin = User.objects.create_user(username="adm", password="testpass123", is_admin=True)
        self.admin_pm = User.objects.create_user(username="adm_pm", password="testpass123", is_admin=True)
        UserProgramRole.objects.create(user=self.admin_pm, program=program, role=ROLE_PROGRAM_MANAGER)

    def tearDown(self):
        shutil.rmtree(self.export_dir, ignore_errors=True)
        super().tearDown()

    def _link(self, contains_pii):
        from tests.test_export_permissions import _create_link
        return _create_link(self.pm, self.export_dir, contains_pii=contains_pii)

    def test_admin_cannot_download_someone_elses_pii_export(self):
        with self.settings(SECURE_EXPORT_DIR=self.export_dir):
            link = self._link(contains_pii=True)
            for username in ("adm", "adm_pm"):
                self.client.login(username=username, password="testpass123")
                resp = self.client.get(f"/reports/download/{link.id}/")
                self.assertEqual(resp.status_code, 403, username)

    def test_admin_can_download_aggregate_export(self):
        with self.settings(SECURE_EXPORT_DIR=self.export_dir):
            link = self._link(contains_pii=False)
            self.client.login(username="adm", password="testpass123")
            resp = self.client.get(f"/reports/download/{link.id}/")
            self.assertEqual(resp.status_code, 200)

    def test_creator_can_download_own_pii_export(self):
        with self.settings(SECURE_EXPORT_DIR=self.export_dir):
            link = self._link(contains_pii=True)
            self.client.login(username="pm", password="testpass123")
            resp = self.client.get(f"/reports/download/{link.id}/")
            self.assertEqual(resp.status_code, 200)


# ---------------------------------------------------------------------------
# Item 6 and 16 — staff login and sign-in code limits
# ---------------------------------------------------------------------------

@override_settings(FIELD_ENCRYPTION_KEY=TEST_KEY, RATELIMIT_ENABLE=False, AUTH_MODE="local", DEMO_MODE=False)
class StaffLoginLimitsTest(_Base):

    def setUp(self):
        super().setUp()
        self.user = User.objects.create_user(username="worker", password="Right-Pass-123")

    def test_account_locks_after_failures_from_many_addresses(self):
        for i in range(10):
            self.client.post("/auth/login/", {"username": "worker", "password": "wrong"},
                             REMOTE_ADDR=f"203.0.113.{i + 1}")
        resp = self.client.post("/auth/login/", {"username": "worker", "password": "Right-Pass-123"},
                                REMOTE_ADDR="198.51.100.7")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Too many failed login attempts")
        self.assertNotIn("_auth_user_id", self.client.session)

    def _start_mfa(self):
        self.user.mfa_secret = "JBSWY3DPEHPK3PXP"
        self.user.mfa_enabled = True
        self.user.save()
        self.client.post("/auth/login/", {"username": "worker", "password": "Right-Pass-123"})
        self.assertIn("_mfa_pending_user_id", self.client.session)

    def test_sign_in_code_cannot_be_reused(self):
        from apps.auth_app.views import _verify_totp

        code = _totp_now("JBSWY3DPEHPK3PXP")
        self.assertTrue(_verify_totp("JBSWY3DPEHPK3PXP", code, user_id=self.user.pk))
        self.assertFalse(_verify_totp("JBSWY3DPEHPK3PXP", code, user_id=self.user.pk))

    def test_mfa_locks_after_wrong_codes(self):
        self._start_mfa()
        for _ in range(10):
            self.client.post("/auth/mfa/verify/", {"code": "000000"})
        resp = self.client.post("/auth/mfa/verify/", {"code": _totp_now("JBSWY3DPEHPK3PXP")})
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/auth/login/", resp.url)
        self.assertNotIn("_auth_user_id", self.client.session)


# ---------------------------------------------------------------------------
# Items 7 and 15 — portal reset code and invite code
# ---------------------------------------------------------------------------

def _enable_portal():
    FeatureToggle.objects.update_or_create(
        feature_key="participant_portal", defaults={"is_enabled": True},
    )


@override_settings(FIELD_ENCRYPTION_KEY=TEST_KEY, EMAIL_HASH_KEY="test-hash", RATELIMIT_ENABLE=False)
class PortalCodeLimitsTest(_Base):

    def setUp(self):
        super().setUp()
        from apps.portal.models import ParticipantUser

        _enable_portal()
        self.cf = ClientFile.objects.create(record_id="PC-900", status="active")
        self.participant = ParticipantUser.objects.create_participant(
            email="p@example.com", client_file=self.cf, display_name="P", password="oldpass123",
        )

    def test_reset_code_cancelled_after_wrong_tries(self):
        with mock.patch("django.core.mail.send_mail") as send:
            self.client.post("/my/password/reset/", {"email": "p@example.com"})
            body = send.call_args[1].get("message") or send.call_args[0][1]
        code = re.search(r"(\d{6})", body).group(1)
        wrong = "000000" if code != "000000" else "111111"
        for _ in range(5):
            self.client.post("/my/password/reset/confirm/", {
                "email": "p@example.com", "code": wrong,
                "new_password": "newSecure99!", "confirm_password": "newSecure99!",
            })
        self.client.post("/my/password/reset/confirm/", {
            "email": "p@example.com", "code": code,
            "new_password": "newSecure99!", "confirm_password": "newSecure99!",
        })
        self.participant.refresh_from_db()
        self.assertTrue(self.participant.check_password("oldpass123"))

    def test_invite_revoked_after_wrong_verbal_codes(self):
        from apps.portal.models import PortalInvite

        cf2 = ClientFile.objects.create(record_id="PC-901", status="active")
        invite = PortalInvite.objects.create(
            client_file=cf2, verbal_code="4821",
            expires_at=timezone.now() + timedelta(days=7),
        )
        data = {
            "verbal_code": "0000", "email": "new@example.com", "display_name": "New",
            "password": "Strong-Pass-123", "confirm_password": "Strong-Pass-123",
        }
        for _ in range(5):
            self.client.post(f"/my/invite/{invite.token}/", data)
        invite.refresh_from_db()
        self.assertEqual(invite.status, "revoked")
        data["verbal_code"] = "4821"
        self.client.post(f"/my/invite/{invite.token}/", data)
        self.assertFalse(
            __import__("apps.portal.models", fromlist=["ParticipantUser"]).ParticipantUser.objects.filter(client_file=cf2).exists()
        )


# ---------------------------------------------------------------------------
# Item 11 — Goal Builder needs the participant-data AI switch
# ---------------------------------------------------------------------------

@override_settings(FIELD_ENCRYPTION_KEY=TEST_KEY, RATELIMIT_ENABLE=False, DEMO_MODE=False)
class GoalBuilderSwitchTest(_Base):

    def setUp(self):
        super().setUp()
        program = Program.objects.create(name="P", status="active")
        self.worker = User.objects.create_user(username="w", password="testpass123")
        UserProgramRole.objects.create(user=self.worker, program=program, role=ROLE_STAFF)
        self.cf = ClientFile.objects.create(status="active", is_demo=False)
        ClientProgramEnrolment.objects.create(client_file=self.cf, program=program, status="active")
        self.client.login(username="w", password="testpass123")

    def test_tools_only_switch_is_not_enough(self):
        with mock.patch("konote.ai.is_ai_available", return_value=True), \
                mock.patch("konote.ai_views._ai_tools_enabled", return_value=True):
            FeatureToggle.objects.update_or_create(
                feature_key="ai_assist_participant_data", defaults={"is_enabled": False},
            )
            for method, url in (
                ("get", f"/ai/goal-builder/{self.cf.pk}/"),
                ("post", f"/ai/goal-builder/{self.cf.pk}/chat/"),
                ("post", f"/ai/goal-builder/{self.cf.pk}/save/"),
            ):
                resp = getattr(self.client, method)(url)
                self.assertEqual(resp.status_code, 403, url)


# ---------------------------------------------------------------------------
# Item 12 — calendar feed stops when the account is turned off
# ---------------------------------------------------------------------------

@override_settings(FIELD_ENCRYPTION_KEY=TEST_KEY, RATELIMIT_ENABLE=False)
class CalendarFeedDeactivatedTest(_Base):

    def test_feed_404_for_deactivated_user(self):
        from apps.events.models import CalendarFeedToken

        user = User.objects.create_user(username="leaver", password="x-pass-12345")
        token = CalendarFeedToken.objects.create(user=user, token=uuid.uuid4().hex)
        self.assertEqual(self.client.get(f"/calendar/{token.token}/feed.ics").status_code, 200)
        user.is_active = False
        user.save()
        self.assertEqual(self.client.get(f"/calendar/{token.token}/feed.ics").status_code, 404)


# ---------------------------------------------------------------------------
# Item 13 — no email contents in the server log
# ---------------------------------------------------------------------------

class RedactedEmailBackendTest(TestCase):

    def test_body_and_subject_not_logged(self):
        from django.core.mail import send_mail

        with self.settings(EMAIL_BACKEND="konote.email_backends.RedactedConsoleBackend"), \
                self.assertLogs("konote.email_backends", level=logging.WARNING) as logs:
            send_mail("Your password reset code", "Your code is 123456", None, ["p@example.com"])
        joined = "\n".join(logs.output)
        self.assertNotIn("123456", joined)
        self.assertNotIn("reset", joined)
        self.assertNotIn("p@example.com", joined)


# ---------------------------------------------------------------------------
# Item 14 — embedded forms leave a signed-in user's cookies alone
# ---------------------------------------------------------------------------

@override_settings(EMBED_ALLOWED_ORIGINS=["https://partner.example"])
class EmbedCookieTest(TestCase):

    def _run(self, authenticated):
        from django.conf import settings
        from konote.middleware.embed_framing import EmbedFramingMiddleware

        def view(request):
            resp = HttpResponse("ok")
            resp.set_cookie(settings.SESSION_COOKIE_NAME, "abc", samesite="Lax")
            return resp

        request = RequestFactory().get("/register/test/?embed=1")
        request.user = mock.Mock(is_authenticated=authenticated)
        request.session = {}
        resp = EmbedFramingMiddleware(view)(request)
        return resp.cookies[settings.SESSION_COOKIE_NAME]["samesite"]

    def test_signed_in_staff_cookie_unchanged(self):
        self.assertEqual(self._run(authenticated=True), "Lax")

    def test_anonymous_visitor_cookie_loosened_for_embed(self):
        self.assertEqual(self._run(authenticated=False), "None")


# ---------------------------------------------------------------------------
# Item 9 — no scripts or styles from public CDNs
# ---------------------------------------------------------------------------

class NoCdnAssetsTest(TestCase):

    def test_templates_do_not_load_from_cdns(self):
        from django.conf import settings

        roots = [os.path.join(settings.BASE_DIR, "templates"), os.path.join(settings.BASE_DIR, "apps")]
        offenders = []
        for root in roots:
            for dirpath, _dirs, files in os.walk(root):
                for name in files:
                    if name.endswith(".html"):
                        path = os.path.join(dirpath, name)
                        with open(path, encoding="utf-8") as fh:
                            if re.search(r"unpkg\.com|cdn\.jsdelivr\.net", fh.read()):
                                offenders.append(path)
        self.assertEqual(offenders, [])

    def test_csp_does_not_allow_cdns(self):
        from django.conf import settings

        directives = settings.CONTENT_SECURITY_POLICY["DIRECTIVES"]
        for key in ("script-src", "style-src"):
            joined = " ".join(str(v) for v in directives[key])
            self.assertNotIn("unpkg.com", joined)
            self.assertNotIn("jsdelivr", joined)
