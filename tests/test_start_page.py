"""The start page: five questions, a starter kit, and only once."""
from io import StringIO

from cryptography.fernet import Fernet
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

import konote.encryption as enc_module
from apps.admin_settings.management.commands.apply_setup import check_config
from apps.admin_settings.models import (
    FeatureToggle, InstanceSetting, TerminologyOverride, get_access_tier,
)
from apps.admin_settings.start_views import KIT_ORDER, load_kit, start_available
from apps.audit.models import AuditLog
from apps.auth_app.models import User
from apps.clients.models import CustomFieldDefinition, CustomFieldGroup
from apps.plans.models import MetricDefinition
from apps.programs.models import Program, UserProgramRole

URL = "/admin/settings/start/"


@override_settings(FIELD_ENCRYPTION_KEY=Fernet.generate_key().decode(), DEMO_MODE=False)
class StartPageTest(TestCase):
    databases = {"default", "audit"}

    def setUp(self):
        enc_module._fernet = None
        self.addCleanup(setattr, enc_module, "_fernet", None)
        call_command("seed", stdout=StringIO())
        self.admin = User.objects.create_user(
            username="boss", password="testpass123", is_admin=True, display_name="Boss")
        self.client.force_login(self.admin)

    def _answers(self, **changes):
        return {
            "kit": "family-services",
            "organization_name": "Carrefour",
            "programs": "Parenting\nYouth\n",
            "sensitive": "no",
            "role": "program_manager",
            **changes,
        }

    def test_first_sign_in_leads_here(self):
        self.assertRedirects(self.client.get("/"), URL)

    def test_only_administrators(self):
        self.client.force_login(User.objects.create_user(username="w", password="x"))
        self.assertEqual(self.client.get(URL).status_code, 403)

    def test_every_kit_names_only_things_that_exist(self):
        for key in KIT_ORDER:
            kit = load_kit(key)
            self.assertEqual(check_config(kit), [], key)
            for part in ("name", "description"):
                self.assertTrue(kit[part]["en"] and kit[part]["fr"], key)
            titles = {g["title"] for g in kit["custom_field_groups"]}
            self.assertEqual(
                CustomFieldGroup.objects.filter(title__in=titles).count(), len(titles), key)
            known = set(CustomFieldDefinition.objects.values_list("group__title", "name"))
            new = {"Safe to Leave a Message?"}
            for group in kit["custom_field_groups"]:
                for field in group.get("fields", []):
                    self.assertTrue(
                        (group["title"], field["name"]) in known or field["name"] in new, field)
            self.assertFalse(kit["features"]["cross_program_note_sharing"], key)

    def test_answers_are_applied(self):
        resp = self.client.post(URL, self._answers())
        self.assertRedirects(resp, "/admin/settings/start/done/")
        self.assertEqual(InstanceSetting.get("organization_name"), "Carrefour")
        self.assertEqual(get_access_tier(), 2)
        self.assertEqual(
            set(Program.objects.values_list("name", "service_model", "is_confidential")),
            {("Parenting", "both", False), ("Youth", "both", False)})
        self.assertEqual(
            UserProgramRole.objects.filter(user=self.admin, role="program_manager").count(), 2)
        self.assertEqual(
            set(MetricDefinition.objects.filter(is_enabled=True).values_list("name", flat=True)),
            {"Goal Progress", "Satisfaction"})
        self.assertFalse(FeatureToggle.objects.get(
            feature_key="cross_program_note_sharing").is_enabled)
        self.assertTrue(AuditLog.objects.using("audit").filter(
            metadata__setting="start_page").exists())
        self.assertEqual(self.client.get("/").status_code, 200)

    def test_sensitive_agency_gets_the_strictest_settings_whatever_the_kit(self):
        self.client.post(URL, self._answers(kit="youth-recreation", sensitive="yes"))
        self.assertEqual(get_access_tier(), 3)
        self.assertFalse(Program.objects.filter(is_confidential=False).exists())

    def test_youth_kit_words_and_forms(self):
        self.client.post(URL, self._answers(kit="youth-recreation", programs="House league"))
        word = TerminologyOverride.objects.get(term_key="client")
        self.assertEqual((word.display_value, word.display_value_fr), ("Player", "Joueur(euse)"))
        self.assertEqual(CustomFieldGroup.objects.get(title="Health & Safety").status, "active")
        self.assertEqual(CustomFieldGroup.objects.get(title="Baseline Status").status, "archived")
        self.assertContains(self.client.get("/admin/settings/start/done/"), "Create your first team")
        self.assertEqual(self.client.get("/groups/create/").status_code, 200)

    def test_youth_kit_asks_for_a_guardian_on_the_new_player_form(self):
        self.client.post(URL, self._answers(kit="youth-recreation"))
        page = self.client.get("/participants/create/")
        for text in ("Parent/Guardian Phone", "Allergies"):
            self.assertContains(page, text)
        self.assertNotContains(page, "Pronouns")
        self.assertNotContains(page, "{#")

    def test_counselling_kit_marks_the_address_for_safety_flags(self):
        self.client.post(URL, self._answers(kit="counselling", sensitive="yes"))
        self.assertTrue(CustomFieldDefinition.objects.get(name="Mailing Address").is_dv_sensitive)
        self.assertContains(self.client.get("/admin/settings/start/done/"), "Add your first client")

    def test_administrator_who_should_not_see_files_gets_no_role(self):
        self.client.post(URL, self._answers(role="none"))
        self.assertFalse(UserProgramRole.objects.exists())
        self.assertContains(self.client.get("/admin/settings/start/done/"), "add yourself")

    def test_missing_answers_save_nothing(self):
        for missing in ("kit", "organization_name", "programs", "sensitive", "role"):
            resp = self.client.post(URL, self._answers(**{missing: ""}))
            self.assertEqual(resp.status_code, 200)
            self.assertIn(missing, resp.context["form"].errors)
        self.assertTrue(start_available())

    def test_repeated_program_names_count_once(self):
        self.client.post(URL, self._answers(programs="Youth\n youth \n\nParenting"))
        self.assertEqual(Program.objects.count(), 2)

    def test_cannot_be_used_twice(self):
        self.client.post(URL, self._answers(kit="counselling", sensitive="yes"))
        resp = self.client.post(URL, self._answers(kit="youth-recreation"))
        self.assertRedirects(resp, "/admin/settings/")
        self.assertEqual(get_access_tier(), 3)
        self.assertEqual(InstanceSetting.get("starter_kit"), "counselling")
        self.assertNotContains(self.client.get("/admin/settings/"), f'href="{URL}"')

    def test_agency_already_running_is_never_offered_it(self):
        Program.objects.create(name="Existing")
        self.assertFalse(start_available())
        self.assertRedirects(self.client.get("/"), "/admin/settings/")

    def test_restarting_keeps_the_choices(self):
        self.client.post(URL, self._answers(kit="youth-recreation"))
        call_command("seed", stdout=StringIO())
        self.assertEqual(CustomFieldGroup.objects.get(title="Health & Safety").status, "active")
        self.assertFalse(MetricDefinition.objects.get(name="PHQ-9 (Depression)").is_enabled)
        self.assertFalse(FeatureToggle.objects.get(feature_key="messaging_email").is_enabled)


@override_settings(FIELD_ENCRYPTION_KEY=Fernet.generate_key().decode(), DEMO_MODE=False)
class SharingDefaultTest(TestCase):
    """Sharing between programs starts off, and updates change nothing."""

    databases = {"default", "audit"}

    def setUp(self):
        enc_module._fernet = None
        self.addCleanup(setattr, enc_module, "_fernet", None)

    def test_new_agency_starts_with_sharing_off(self):
        call_command("seed", stdout=StringIO())
        self.assertFalse(FeatureToggle.objects.get(
            feature_key="cross_program_note_sharing").is_enabled)

    def test_existing_agency_is_left_alone(self):
        Program.objects.create(name="Existing")
        call_command("seed", stdout=StringIO())
        self.assertFalse(FeatureToggle.objects.filter(
            feature_key="cross_program_note_sharing").exists())


class CheckConfigTest(TestCase):
    def test_unknown_names_stop_the_file(self):
        import json
        import tempfile

        config = {
            "terminology": {"clientt": "Player"},
            "features": {"grops": True},
            "metrics_enabled": ["No such measure"],
            "programs": [{"name": "A", "service_model": "sometimes"}],
        }
        with tempfile.NamedTemporaryFile("w", suffix=".json") as f:
            json.dump(config, f)
            f.flush()
            with self.assertRaises(CommandError) as caught:
                call_command("apply_setup", f.name, stdout=StringIO())
        for word in ("clientt", "grops", "No such measure", "sometimes"):
            self.assertIn(word, str(caught.exception))
        self.assertFalse(Program.objects.exists())
