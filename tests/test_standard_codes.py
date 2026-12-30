"""Matching programs, metrics and goals to published code lists."""
from datetime import timedelta
from unittest.mock import Mock, patch

from cryptography.fernet import Fernet
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone

import konote.encryption as enc_module
from apps.admin_settings import standard_codes as codes
from apps.admin_settings.models import (
    CidsCodeList, FeatureToggle, InstanceSetting, TaxonomyMapping,
)
from apps.audit.models import AuditLog
from apps.auth_app.constants import ROLE_PROGRAM_MANAGER, ROLE_STAFF
from apps.auth_app.models import User
from apps.clients.models import ClientAccessBlock, ClientFile, ClientProgramEnrolment
from apps.notes.models import ProgressNote
from apps.plans.models import MetricDefinition, PlanSection, PlanTarget
from apps.programs.models import Program, UserProgramRole

TEST_KEY = Fernet.generate_key().decode()
URL = "/manage/standard-codes/"
CSV = (
    '"URL","CODE","LABEL_EN","DESCRIPTION_EN"\n'
    '"https://metadata.un.org/sdg/1","1","Goal 1: No poverty","End poverty, in all its forms"\n'
    '"https://metadata.un.org/sdg/4","4","Goal 4: Quality education","Learning for all"\n'
)


@override_settings(
    FIELD_ENCRYPTION_KEY=TEST_KEY, OPENROUTER_API_KEY="", INSIGHTS_API_BASE="",
    INSIGHTS_ALLOWED_HOSTS=[], DEMO_MODE=False,
)
class StandardCodesBase(TestCase):
    databases = {"default", "audit"}

    def setUp(self):
        enc_module._fernet = None
        cache.clear()
        self.addCleanup(cache.clear)
        self.program = Program.objects.create(name="School Success", description="Tutoring")
        self.other = Program.objects.create(name="Other")
        self.admin = User.objects.create_user(username="adm", password="x", is_admin=True)
        self.manager = User.objects.create_user(username="pm", password="x")
        UserProgramRole.objects.create(
            user=self.manager, program=self.program, role=ROLE_PROGRAM_MANAGER)
        for code, label in (("3", "Goal 3: Good health"), ("4", "Goal 4: Quality education")):
            CidsCodeList.objects.create(
                list_name="SDGImpacts", code=code, label=label, version_date=timezone.localdate())
        self.goal = self.make_goal("Finish my education", "Zephyrine wants a diploma")
        self.client.force_login(self.manager)

    def make_goal(self, name, words="", program=None, **client_fields):
        client = ClientFile(**client_fields)
        client.first_name, client.last_name = "Zephyrine", "Quillfeather"
        client.save()
        program = program or self.program
        ClientProgramEnrolment.objects.create(client_file=client, program=program, status="active")
        section = PlanSection.objects.create(client_file=client, name="Learning", program=program)
        goal = PlanTarget(plan_section=section, client_file=client)
        goal.name, goal.client_goal = name, words
        goal.save()
        return goal

    def post(self, path, **data):
        return self.client.post(URL + path, {"kind": "goal", "list": "SDGImpacts", **data})

    def draft(self, **fields):
        return TaxonomyMapping.objects.create(**{
            "taxonomy_system": "sdg", "taxonomy_list_name": "SDGImpacts", "taxonomy_code": "4",
            "taxonomy_label": "Goal 4: Quality education", "mapping_status": "draft", **fields})


class CodeListTest(StandardCodesBase):

    def test_lists_are_replaced_and_a_failed_list_keeps_its_codes(self):
        CidsCodeList.objects.create(list_name="ICNPOsector", code="1", label="Culture")

        def get(url, timeout):
            if "SDG" not in url:
                raise codes.requests.ConnectionError("no route")
            return Mock(content=CSV.encode("utf-8"))

        self.client.force_login(self.admin)
        with patch.object(codes.requests, "get", side_effect=get) as mock_get:
            resp = self.client.post(URL + "load/", follow=True)
        self.assertEqual(
            mock_get.call_args_list[0].args[0],
            "https://codelist.commonapproach.org/SDGImpacts.csv")
        self.assertContains(resp, "These lists could not be loaded")
        self.assertEqual(
            set(CidsCodeList.objects.filter(list_name="SDGImpacts").values_list("code", flat=True)),
            {"1", "4"})
        self.assertTrue(CidsCodeList.objects.filter(list_name="ICNPOsector").exists())

    def test_an_error_page_does_not_empty_a_list(self):
        with patch.object(codes.requests, "get", return_value=Mock(content=b"<html>Sorry</html>")):
            self.assertEqual(len(codes.load_code_lists()), len(codes.CODE_LISTS))
        self.assertEqual(CidsCodeList.objects.count(), 2)

    def test_only_administrators_load_lists(self):
        with patch.object(codes.requests, "get") as mock_get:
            self.assertEqual(self.client.post(URL + "load/").status_code, 403)
        mock_get.assert_not_called()


class WhoSeesWhatTest(StandardCodesBase):

    def test_staff_cannot_open_the_page(self):
        UserProgramRole.objects.update(role=ROLE_STAFF)
        self.assertEqual(self.client.get(URL).status_code, 403)

    def test_administrator_sees_no_goals(self):
        self.client.force_login(self.admin)
        resp = self.client.get(URL, {"kind": "goal"})
        self.assertNotContains(resp, "Finish my education")
        self.assertNotContains(resp, 'href="?kind=goal"')
        self.assertContains(self.client.get(URL), "School Success")

    def test_manager_sees_only_their_own_programs(self):
        self.make_goal("Secret goal", program=self.other)
        resp = self.client.get(URL, {"kind": "goal"})
        self.assertContains(resp, "Finish my education")
        self.assertNotContains(resp, "Secret goal")
        self.assertNotContains(self.client.get(URL), "<h2>Other</h2>")

    def test_blocked_and_practice_people_are_left_out(self):
        blocked = self.make_goal("Blocked goal")
        ClientAccessBlock.objects.create(
            user=self.manager, client_file=blocked.client_file, reason="conflict")
        self.make_goal("Practice goal", is_demo=True)
        resp = self.client.get(URL, {"kind": "goal"})
        self.assertNotContains(resp, "Blocked goal")
        self.assertNotContains(resp, "Practice goal")
        mapping = self.draft(plan_target=blocked)
        self.assertEqual(self.post(f"review/{mapping.pk}/", action="approve").status_code, 403)
        self.assertEqual(self.post(f"pick/{blocked.pk}/", code="4").status_code, 404)

    def test_clinical_safeguards_need_an_access_grant(self):
        InstanceSetting.objects.update_or_create(
            setting_key="access_tier", defaults={"setting_value": "3"})
        cache.clear()
        self.assertNotContains(self.client.get(URL, {"kind": "goal"}), "Finish my education")

        from apps.auth_app.models import AccessGrant, AccessGrantReason
        AccessGrant.objects.create(
            user=self.manager, program=self.program, justification="Review",
            reason=AccessGrantReason.objects.create(label="Supervision"),
            expires_at=timezone.now() + timedelta(days=1))
        self.assertContains(self.client.get(URL, {"kind": "goal"}), "Finish my education")

    def test_manager_cannot_code_an_agency_wide_metric(self):
        metric = MetricDefinition.objects.create(name="Shared", definition="d", category="general")
        mapping = self.draft(metric_definition=metric)
        resp = self.post(f"review/{mapping.pk}/", kind="metric", action="approve")
        self.assertEqual(resp.status_code, 403)


@override_settings(
    OPENROUTER_API_KEY="or-key", INSIGHTS_API_BASE="https://ai.example.org/v1", INSIGHTS_API_KEY="own",
)
class SuggestTest(StandardCodesBase):

    def reply(self, text):
        response = Mock(is_redirect=False)
        response.json.return_value = {"choices": [{"message": {"content": text}}]}
        return patch("konote.ai.requests.post", return_value=response)

    def allow_participant_ai(self):
        FeatureToggle.objects.create(feature_key="ai_assist_participant_data", is_enabled=True)

    def test_goals_are_matched_by_words_and_never_sent_by_default(self):
        with self.reply("{}") as mock_post:
            resp = self.client.post(
                URL + "suggest/", {"kind": "goal", "list": "SDGImpacts"}, follow=True)
        mock_post.assert_not_called()
        mapping = TaxonomyMapping.objects.get()
        self.assertEqual((mapping.plan_target, mapping.taxonomy_code), (self.goal, "4"))
        self.assertEqual(mapping.mapping_status, "draft")
        self.assertContains(resp, "Nothing is sent to AI")

    def test_goals_go_only_to_the_agencys_service_without_names(self):
        self.allow_participant_ai()
        answer = (f'{{"items": [{{"id": {self.goal.pk}, "codes": ['
                  '{"code": "4", "reason": "Wants a diploma"}, {"code": "99", "reason": "x"}]}]}')
        with self.reply(answer) as mock_post:
            self.post("suggest/")
        self.assertEqual(
            mock_post.call_args.args[0], "https://ai.example.org/v1/chat/completions")
        sent = str(mock_post.call_args)
        self.assertIn("diploma", sent)
        self.assertNotIn("Zephyrine", sent)
        mapping = TaxonomyMapping.objects.get()
        self.assertEqual(mapping.mapping_source, "ai_suggested")
        self.assertEqual(mapping.rationale, "")  # It could repeat the person's words
        log = AuditLog.objects.using("audit").get(resource_type="ai_request")
        self.assertEqual(log.metadata["items"], 1)

    def test_programs_go_to_openrouter(self):
        answer = (f'{{"items": [{{"id": {self.program.pk}, "codes": '
                  '[{"code": "4", "reason": "It is about school"}]}]}')
        with self.reply(answer) as mock_post:
            self.post("suggest/", kind="program")
        self.assertIn("openrouter.ai", mock_post.call_args.args[0])
        self.assertEqual(TaxonomyMapping.objects.get().rationale, "It is about school")

    def test_scale_drafted_from_a_goal_is_not_sent(self):
        from apps.plans.views import GOAL_DRAFT_AUTHOR
        metric = MetricDefinition(
            name="Education steps", definition="d", category="custom", owning_program=self.program)
        metric.append_rationale(note="n", author=GOAL_DRAFT_AUTHOR)
        metric.save()
        with self.reply("{}") as mock_post:
            self.post("suggest/", kind="metric")
        mock_post.assert_not_called()
        self.assertEqual(TaxonomyMapping.objects.get().mapping_source, "system_suggested")

    def test_words_are_used_when_ai_does_not_answer(self):
        self.allow_participant_ai()
        with self.reply("I cannot help"):
            resp = self.client.post(
                URL + "suggest/", {"kind": "goal", "list": "SDGImpacts"}, follow=True)
        self.assertContains(resp, "AI did not answer")
        self.assertEqual(TaxonomyMapping.objects.get().mapping_source, "system_suggested")

    def test_a_dismissed_code_is_not_suggested_again(self):
        self.draft(plan_target=self.goal, mapping_status="rejected")
        self.post("suggest/")
        self.assertFalse(TaxonomyMapping.objects.filter(mapping_status="draft").exists())


class ReviewTest(StandardCodesBase):

    def test_approve_then_remove(self):
        mapping = self.draft(plan_target=self.goal)
        self.post(f"review/{mapping.pk}/", action="approve")
        mapping.refresh_from_db()
        self.assertEqual((mapping.mapping_status, mapping.reviewed_by), ("approved", self.manager))
        log = AuditLog.objects.using("audit").get(resource_type="standard_code")
        self.assertNotIn("education", str(log.metadata).lower())
        self.post(f"review/{mapping.pk}/", action="dismiss")
        mapping.refresh_from_db()
        self.assertEqual(mapping.mapping_status, "rejected")

    def test_pick_a_code_by_hand(self):
        self.post(f"pick/{self.goal.pk}/", code="3")
        self.assertEqual(codes.approved().get().taxonomy_label, "Goal 3: Good health")
        self.post(f"pick/{self.goal.pk}/", code="made up")
        self.assertEqual(codes.approved().count(), 1)

    def test_a_goal_with_a_code_can_be_deleted(self):
        self.draft(plan_target=self.goal, mapping_status="approved")
        self.goal.client_file.delete()
        self.assertFalse(TaxonomyMapping.objects.exists())


class ReportTest(StandardCodesBase):

    def report(self):
        from apps.reports.funder_report import program_report
        from apps.reports.service import ServicePeriod
        return program_report(ServicePeriod([self.program]))["codes"]

    def serve(self, goal):
        ProgressNote.objects.create(
            client_file=goal.client_file, author=self.manager, author_program=self.program)

    def test_only_approved_codes_are_printed(self):
        self.draft(program=self.program)
        self.assertIsNone(self.report())
        TaxonomyMapping.objects.update(mapping_status="approved")
        self.assertEqual(self.report()["work"][0]["item"], "School Success")

    def test_goals_are_counted_by_person_and_small_counts_hidden(self):
        self.serve(self.goal)
        self.draft(plan_target=self.goal, mapping_status="approved")
        self.assertEqual(self.report()["goals"][0]["people"], "< 5")
        for number in range(5):
            goal = self.make_goal(f"Education {number}")
            self.serve(goal)
            self.draft(plan_target=goal, mapping_status="approved")
        self.assertEqual(self.report()["goals"][0]["people"], 6)

    def test_confidential_programs_print_no_goals(self):
        self.serve(self.goal)
        self.draft(plan_target=self.goal, mapping_status="approved")
        self.program.is_confidential = True
        self.program.save()
        self.assertIsNone(self.report())

    def test_every_kind_of_report_prints_the_codes(self):
        from apps.reports.export_engine import generate_template_report
        from apps.reports.models import Partner, ReportSection, ReportTemplate
        self.draft(program=self.program, mapping_status="approved")
        partner = Partner.objects.create(name="Funder", partner_type="funder")
        partner.programs.add(self.program)
        template = ReportTemplate.objects.create(name="Annual", partner=partner)
        today = timezone.localdate()

        def report(kind):
            return generate_template_report(
                template, today - timedelta(days=30), today, "2026", self.manager, kind)[0]

        self.assertIn("Goal 4: Quality education", report("csv"))
        self.assertIn("Goal 4: Quality education", report("html"))
        ReportSection.objects.create(
            report_template=template, section_type="standards_alignment", title="Standards")
        self.assertIn("Goal 4: Quality education", report("html"))

    def test_build_a_report_prints_the_codes(self):
        from apps.reports.build_report import collect, to_csv
        from apps.reports.forms import MetricExportForm
        self.draft(program=self.program, mapping_status="approved")
        form = MetricExportForm({
            "program": self.program.pk, "period": str(timezone.localdate().year),
            "format": "csv", "recipient": "self", "recipient_reason": "Test",
        }, user=self.manager)
        self.assertTrue(form.is_valid(), form.errors)
        found = collect(form, [self.program], self.manager, totals_only=True)
        self.assertIn("Goal 4: Quality education", to_csv(found))

    def test_page_in_french(self):
        self.manager.preferred_language = "fr"
        self.manager.save()
        self.client.force_login(self.manager)
        self.client.cookies["django_language"] = "fr"
        resp = self.client.get(URL, {"kind": "goal"})
        self.assertContains(resp, "Codes normalisés")
        self.assertContains(resp, "Objectifs de développement durable")
