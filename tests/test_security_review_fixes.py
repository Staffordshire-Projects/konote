"""Regression tests for the December 2026 security review fixes.

1. Program managers cannot reset passwords or edit admins/managers.
2. Demo accounts cannot sign in (or stay signed in) when DEMO_MODE is off,
   and demo admins cannot change user accounts.
3. The Django admin site is not routed on live sites.
4. The ClientAccessBlock list is enforced on every client-scoped URL.
"""
import importlib
import os
from unittest import mock

from cryptography.fernet import Fernet
from django.test import TestCase, override_settings
from django.urls import clear_url_caches

import konote.encryption as enc_module
from apps.auth_app.constants import ROLE_PROGRAM_MANAGER, ROLE_STAFF
from apps.auth_app.models import User
from apps.clients.models import ClientAccessBlock, ClientFile, ClientProgramEnrolment
from apps.plans.models import PlanSection, PlanTarget
from apps.programs.models import Program, UserProgramRole

TEST_KEY = Fernet.generate_key().decode()


class _Base(TestCase):
    databases = {"default", "audit"}

    def setUp(self):
        from django.core.cache import cache

        enc_module._fernet = None
        cache.clear()

    def tearDown(self):
        from django.core.cache import cache

        enc_module._fernet = None
        cache.clear()


# ---------------------------------------------------------------------------
# 1. Managers and other users' accounts
# ---------------------------------------------------------------------------

@override_settings(FIELD_ENCRYPTION_KEY=TEST_KEY, RATELIMIT_ENABLE=False, DEMO_MODE=False)
class ManagerCannotTakeOverAccountsTest(_Base):

    def setUp(self):
        super().setUp()
        self.program = Program.objects.create(name="Housing", status="active")
        self.pm = User.objects.create_user(
            username="pm1", password="pm-pass-12345", display_name="PM One",
        )
        UserProgramRole.objects.create(user=self.pm, program=self.program, role=ROLE_PROGRAM_MANAGER)

        self.admin = User.objects.create_user(
            username="admin1", password="admin-pass-12345", display_name="Admin One", is_admin=True,
        )
        UserProgramRole.objects.create(user=self.admin, program=self.program, role=ROLE_STAFF)

        self.other_pm = User.objects.create_user(
            username="pm2", password="pm2-pass-12345", display_name="PM Two",
        )
        UserProgramRole.objects.create(user=self.other_pm, program=self.program, role=ROLE_PROGRAM_MANAGER)

        self.staff = User.objects.create_user(
            username="staff1", password="staff-pass-12345", display_name="Staff One",
        )
        UserProgramRole.objects.create(user=self.staff, program=self.program, role=ROLE_STAFF)

        self.client.login(username="pm1", password="pm-pass-12345")

    def _edit(self, user, **extra):
        data = {"display_name": user.display_name, "email": "", "new_password": "Hijacked-Pass-999"}
        data.update(extra)
        return self.client.post(f"/manage/users/{user.pk}/edit/", data)

    def test_pm_cannot_edit_admin(self):
        resp = self._edit(self.admin)
        self.assertEqual(resp.status_code, 403)
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.check_password("admin-pass-12345"))
        self.assertTrue(self.admin.is_admin)

    def test_pm_cannot_edit_other_manager(self):
        resp = self._edit(self.other_pm)
        self.assertEqual(resp.status_code, 403)
        self.other_pm.refresh_from_db()
        self.assertTrue(self.other_pm.check_password("pm2-pass-12345"))

    def test_pm_cannot_deactivate_other_manager(self):
        resp = self.client.post(f"/manage/users/{self.other_pm.pk}/deactivate/")
        self.assertEqual(resp.status_code, 403)
        self.other_pm.refresh_from_db()
        self.assertTrue(self.other_pm.is_active)

    def test_pm_cannot_set_staff_password(self):
        resp = self._edit(self.staff, display_name="Staff Renamed")
        self.assertEqual(resp.status_code, 302)
        self.staff.refresh_from_db()
        self.assertEqual(self.staff.display_name, "Staff Renamed")
        self.assertTrue(self.staff.check_password("staff-pass-12345"))

    def test_admin_can_still_set_password(self):
        self.client.logout()
        self.client.login(username="admin1", password="admin-pass-12345")
        resp = self._edit(self.staff, is_active="on")
        self.assertEqual(resp.status_code, 302)
        self.staff.refresh_from_db()
        self.assertTrue(self.staff.check_password("Hijacked-Pass-999"))


# ---------------------------------------------------------------------------
# 2. Demo accounts
# ---------------------------------------------------------------------------

@override_settings(FIELD_ENCRYPTION_KEY=TEST_KEY, RATELIMIT_ENABLE=False, AUTH_MODE="local")
class DemoAccountTest(_Base):

    def setUp(self):
        super().setUp()
        self.demo_admin = User.objects.create_user(
            username="demo-admin", password="demo1234", display_name="Alex Admin",
            is_admin=True, is_demo=True,
        )

    @override_settings(DEMO_MODE=False)
    def test_demo_login_refused_when_demo_mode_off(self):
        resp = self.client.post("/auth/login/", {"username": "demo-admin", "password": "demo1234"})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Invalid username or password")
        self.assertNotIn("_auth_user_id", self.client.session)

    @override_settings(DEMO_MODE=True)
    def test_demo_login_allowed_when_demo_mode_on(self):
        resp = self.client.post("/auth/login/", {"username": "demo-admin", "password": "demo1234"})
        self.assertEqual(resp.status_code, 302)
        self.assertIn("_auth_user_id", self.client.session)

    def test_open_demo_session_ended_when_demo_mode_off(self):
        with self.settings(DEMO_MODE=True):
            self.client.login(username="demo-admin", password="demo1234")
        with self.settings(DEMO_MODE=False):
            resp = self.client.get("/manage/users/")
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/auth/login/", resp.url)
        self.assertNotIn("_auth_user_id", self.client.session)

    @override_settings(DEMO_MODE=True)
    def test_demo_admin_cannot_create_users(self):
        self.client.login(username="demo-admin", password="demo1234")
        resp = self.client.post("/manage/users/new/", {
            "username": "sneaky", "display_name": "Sneaky", "is_admin": "on",
            "password": "Sneaky-Pass-12345", "password_confirm": "Sneaky-Pass-12345",
        })
        self.assertEqual(resp.status_code, 403)
        self.assertFalse(User.objects.filter(username="sneaky").exists())

    @override_settings(DEMO_MODE=True)
    def test_demo_admin_cannot_change_real_user_password(self):
        real = User.objects.create_user(username="real", password="Real-Pass-12345", display_name="Real")
        self.client.login(username="demo-admin", password="demo1234")
        resp = self.client.post(f"/manage/users/{real.pk}/edit/", {
            "display_name": "Real", "new_password": "Hijacked-Pass-999", "is_active": "on",
        })
        self.assertEqual(resp.status_code, 403)
        real.refresh_from_db()
        self.assertTrue(real.check_password("Real-Pass-12345"))


# ---------------------------------------------------------------------------
# 3. Django admin site
# ---------------------------------------------------------------------------

class DjangoAdminRoutingTest(TestCase):

    def _has_django_admin_route(self):
        import konote.urls
        importlib.reload(konote.urls)
        clear_url_caches()
        return any(str(p.pattern) == "django-admin/" for p in konote.urls.urlpatterns)

    def tearDown(self):
        import konote.urls
        importlib.reload(konote.urls)
        clear_url_caches()

    def test_off_on_live_sites(self):
        with self.settings(DEBUG=False), mock.patch.dict(os.environ, {"ENABLE_DJANGO_ADMIN": ""}):
            self.assertFalse(self._has_django_admin_route())

    def test_can_be_turned_on_for_maintenance(self):
        with self.settings(DEBUG=False), mock.patch.dict(os.environ, {"ENABLE_DJANGO_ADMIN": "true"}):
            self.assertTrue(self._has_django_admin_route())


# ---------------------------------------------------------------------------
# 4. "Block this worker from this client"
# ---------------------------------------------------------------------------

@override_settings(FIELD_ENCRYPTION_KEY=TEST_KEY, RATELIMIT_ENABLE=False, DEMO_MODE=False)
class ClientAccessBlockEnforcementTest(_Base):

    def setUp(self):
        super().setUp()
        self.program = Program.objects.create(name="Housing", status="active")
        self.worker = User.objects.create_user(
            username="worker", password="worker-pass-12345", display_name="Worker",
        )
        UserProgramRole.objects.create(user=self.worker, program=self.program, role=ROLE_STAFF)

        self.client_file = ClientFile.objects.create(is_demo=False, status="active")
        self.client_file.first_name = "Jane"
        self.client_file.last_name = "Doe"
        self.client_file.save()
        ClientProgramEnrolment.objects.create(
            client_file=self.client_file, program=self.program, status="active",
        )
        section = PlanSection.objects.create(
            client_file=self.client_file, name="Housing", program=self.program,
        )
        self.target = PlanTarget.objects.create(plan_section=section, client_file=self.client_file)

        self.client.login(username="worker", password="worker-pass-12345")

    def _block(self):
        ClientAccessBlock.objects.create(
            user=self.worker, client_file=self.client_file,
            reason="DV safety", created_by=self.worker,
        )

    def test_unblocked_worker_can_open_edit_page(self):
        resp = self.client.get(f"/participants/{self.client_file.pk}/edit/")
        self.assertEqual(resp.status_code, 200)

    def test_blocked_worker_cannot_open_edit_page(self):
        self._block()
        resp = self.client.get(f"/participants/{self.client_file.pk}/edit/")
        self.assertEqual(resp.status_code, 403)

    def test_blocked_worker_cannot_create_portal_login_link(self):
        from apps.portal.models import StaffAssistedLoginToken

        self._block()
        resp = self.client.post(f"/participants/{self.client_file.pk}/portal/staff-login/")
        self.assertEqual(resp.status_code, 403)
        self.assertFalse(StaffAssistedLoginToken.objects.exists())

    def test_blocked_worker_cannot_open_goal_builder(self):
        self._block()
        with mock.patch("konote.ai_views._ai_tools_enabled", return_value=True):
            resp = self.client.get(f"/ai/goal-builder/{self.client_file.pk}/")
        self.assertEqual(resp.status_code, 403)
        self.assertNotContains(resp, "Jane", status_code=403)

    def test_blocked_worker_cannot_edit_plan_target(self):
        self._block()
        resp = self.client.get(f"/plans/targets/{self.target.pk}/edit/")
        self.assertEqual(resp.status_code, 403)

    def test_real_worker_cannot_open_demo_client(self):
        demo_client = ClientFile.objects.create(is_demo=True, status="active")
        ClientProgramEnrolment.objects.create(
            client_file=demo_client, program=self.program, status="active",
        )
        resp = self.client.get(f"/participants/{demo_client.pk}/edit/")
        self.assertEqual(resp.status_code, 403)
