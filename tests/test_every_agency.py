"""Scheduled work reaches every agency, and settings reach the web container."""
import os
import re
import tempfile
from contextlib import contextmanager
from io import StringIO
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, TestCase, override_settings

from apps.tenants import schemas

ROOT = Path(settings.BASE_DIR)


class RunForEachTest(SimpleTestCase):
    """SQLite has no schemas, so the database connection is a stand-in here."""

    def _connection(self, current):
        return mock.patch.object(schemas, "connection", mock.Mock(schema_name=current))

    def _agencies(self, *names):
        manager = mock.Mock()
        manager.order_by.return_value.values_list.return_value = list(names)
        return mock.patch("apps.tenants.models.Agency.objects", manager)

    @mock.patch("django_tenants.utils.schema_exists", lambda name: name != "gone")
    def test_main_schema_and_every_agency_that_exists(self):
        with self._connection("public"), self._agencies("north", "public", "gone", "south"):
            self.assertEqual(schemas.schemas_to_run(), ["public", "north", "south"])

    def test_command_started_for_one_agency_stays_there(self):
        with self._connection("north"), self._agencies("north", "south"):
            self.assertEqual(schemas.schemas_to_run(), ["north"])

    @mock.patch("django_tenants.utils.schema_exists", lambda name: name != "gone")
    def test_key_change_reaches_agencies_without_a_key_of_their_own(self):
        from apps.auth_app.management.commands import rotate_encryption_key as command

        manager = mock.Mock()
        manager.filter.return_value.values_list.return_value = ["public", "north", "gone"]
        # A real connection has no introspection.schema_names(), so neither does this
        connection = mock.Mock(spec=["set_schema"])
        with (
            mock.patch.object(command, "connection", connection),
            mock.patch("apps.tenants.models.Agency.objects", manager),
        ):
            self.assertEqual(command._schemas_using_main_key(), ["north"])

    def test_one_failure_does_not_stop_the_others(self):
        visited = []

        @contextmanager
        def enter(name):
            visited.append(name)
            yield

        def work():
            if visited[-1] == "north":
                raise RuntimeError("boom")

        with (
            mock.patch.object(schemas, "schemas_to_run", return_value=["public", "north", "south"]),
            mock.patch.object(schemas, "in_schema", enter),
            self.assertLogs(schemas.logger, "ERROR"),
        ):
            self.assertEqual(schemas.run_for_each(work), ["north"])
        self.assertEqual(visited, ["public", "north", "south"])


class CommandsCoverEveryAgencyTest(TestCase):
    databases = {"default", "audit"}

    def test_each_command_visits_every_schema_and_reports_failure(self):
        for command, work in (
            ("execute_pending_erasures", "_run_due"),
            ("delete_old_drafts", "_delete"),
            ("cleanup_expired_exports", "_delete_expired_links"),
        ):
            app = {"execute_pending_erasures": "clients", "delete_old_drafts": "notes",
                   "cleanup_expired_exports": "reports"}[command]
            path = f"apps.{app}.management.commands.{command}.Command.{work}"
            with (
                self.subTest(command=command),
                mock.patch.object(schemas, "schemas_to_run", return_value=["public", "north"]),
                tempfile.TemporaryDirectory() as folder,
                override_settings(SECURE_EXPORT_DIR=folder),
            ):
                with mock.patch(path) as called:
                    call_command(command, stdout=StringIO())
                self.assertEqual(called.call_count, 2)
                with (
                    mock.patch(path, side_effect=[None, RuntimeError("boom")]),
                    self.assertLogs(schemas.logger, "ERROR"),
                    self.assertRaisesMessage(CommandError, "north"),
                ):
                    call_command(command, stdout=StringIO())

    def test_export_clean_up_keeps_files_of_other_agencies(self):
        with tempfile.TemporaryDirectory() as folder, override_settings(SECURE_EXPORT_DIR=folder):
            for name in ("theirs.csv", "orphan.csv"):
                Path(folder, name).write_text("x")
            with mock.patch(
                "apps.reports.management.commands.cleanup_expired_exports.Command._paths_in_use",
                return_value={os.path.join(folder, "theirs.csv")},
            ):
                call_command("cleanup_expired_exports", stdout=StringIO())
            self.assertEqual(os.listdir(folder), ["theirs.csv"])


class DockerSettingsTest(SimpleTestCase):
    def test_settings_in_the_example_file_reach_the_web_container(self):
        """A setting in .env does nothing unless docker-compose.yml passes it on."""
        compose = (ROOT / "docker-compose.yml").read_text()
        web = compose[compose.index("\n  web:"):compose.index("\n  db:")]
        passed = set(re.findall(r"^      - ([A-Z_]+)=", web, re.M))
        documented = set(re.findall(
            r"^#? ?([A-Z][A-Z_]+)=", (ROOT / ".env.example").read_text(), re.M))
        used = "".join(
            path.read_text() for folder in ("konote", "apps") for path in (ROOT / folder).rglob("*.py"))
        used = set(re.findall(r"environ(?:\.get\(|\[)\s*[\"']([A-Z_]+)", used))
        missing = documented & used - passed
        # The folder is inside the container; the others are set by the file itself
        self.assertEqual(missing - {"SECURE_EXPORT_DIR"}, set())
        self.assertTrue({"TRUSTED_PROXY_CIDRS", "ENABLE_DJANGO_ADMIN"} <= passed & used)
