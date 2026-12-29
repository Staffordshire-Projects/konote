"""A worker sees and changes only records that belong to their own programs.

Sharing a client with another program is not enough to open that program's
notes, goals, events, alerts or messages.
"""
from datetime import timedelta

from cryptography.fernet import Fernet
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

import konote.encryption as enc_module
from apps.reports.utils import get_current_fiscal_year
from apps.admin_settings.models import FeatureToggle
from apps.auth_app.models import User
from apps.clients.helpers import get_client_tab_counts
from apps.clients.models import ClientFile, ClientProgramEnrolment
from apps.clients.views import _get_last_contact_dates
from apps.communications.models import StaffMessage
from apps.events.models import Alert, AlertCancellationRecommendation, Event, Meeting
from apps.notes.models import MetricValue, ProgressNote, ProgressNoteTarget
from apps.notes.views import _compute_auto_calc_values
from apps.plans.models import MetricDefinition, PlanSection, PlanTarget, PlanTargetMetric
from apps.programs.models import Program, UserProgramRole
from apps.reports.insights import get_structured_insights
from apps.reports import person_export

TEST_KEY = Fernet.generate_key().decode()


@override_settings(FIELD_ENCRYPTION_KEY=TEST_KEY)
class ProgramBoundaryTest(TestCase):
    databases = {"default", "audit"}

    def setUp(self):
        enc_module._fernet = None
        cache.clear()
        self.own = Program.objects.create(name="Family", service_model="both")
        self.other = Program.objects.create(name="Private Program", is_confidential=True)
        self.worker = self._user("worker", (self.own, "staff"))
        self.manager = self._user("manager", (self.own, "program_manager"))
        self.other_worker = self._user("other", (self.other, "staff"))
        self.other_manager = self._user("othermanager", (self.other, "program_manager"))
        self.both = self._user("both", (self.own, "staff"), (self.other, "staff"))

        self.person = ClientFile()
        self.person.first_name, self.person.last_name = "Shared", "Person"
        self.person.status = "active"
        self.person.consent_given_at = timezone.now()
        self.person.save()
        for program in (self.own, self.other):
            ClientProgramEnrolment.objects.create(
                client_file=self.person, program=program, status="active")

        self.metric = MetricDefinition.objects.create(
            name="Mood", definition="x", min_value=0, max_value=10, unit="score", category="custom")
        self.mine = self._records(self.own, self.worker, "Own")
        self.theirs = self._records(self.other, self.other_worker, "Private")

    def tearDown(self):
        enc_module._fernet = None
        cache.clear()

    def _user(self, name, *roles):
        user = User.objects.create_user(username=name, password="testpass123", display_name=name)
        for program, role in roles:
            UserProgramRole.objects.create(user=user, program=program, role=role)
        return user

    def _records(self, program, author, word):
        section = PlanSection.objects.create(
            client_file=self.person, name=f"{word} section", program=program)
        target = PlanTarget(plan_section=section, client_file=self.person)
        target.name = f"{word} goal"
        target.save()
        ptm = PlanTargetMetric.objects.create(plan_target=target, metric_def=self.metric)
        note = ProgressNote(
            client_file=self.person, author=author, author_program=program,
            note_type="full", engagement_observation="engaged")
        note.summary = f"{word} summary"
        note.save()
        entry = ProgressNoteTarget(
            progress_note=note, plan_target=target, progress_descriptor="shifting")
        entry.client_words = f"{word} words"
        entry.save()
        MetricValue.objects.create(progress_note_target=entry, metric_def=self.metric, value="7")
        event = Event.objects.create(
            client_file=self.person, author_program=program, title=f"{word} event",
            start_timestamp=timezone.now() + timedelta(days=1))
        Meeting.objects.create(event=event, status="scheduled")
        alert = Alert(client_file=self.person, author=author, author_program=program)
        alert.content = f"{word} alert"
        alert.save()
        recommendation = AlertCancellationRecommendation.objects.create(
            alert=alert, recommended_by=author, assessment=f"{word} assessment")
        message = StaffMessage(client_file=self.person, left_by=author, author_program=program)
        message.content = f"{word} message"
        message.save()
        return {
            "section": section, "target": target, "ptm": ptm, "note": note, "event": event,
            "alert": alert, "recommendation": recommendation, "message": message,
        }

    def _url(self, name, records, key, with_client=False):
        args = [records[key].pk]
        if with_client:
            args.insert(0, self.person.pk)
        return reverse(name, args=args)

    def _share(self, value):
        self.person.cross_program_sharing = value
        self.person.save()
        cache.clear()

    # --- opening one record by its address ---

    STAFF_PAGES = [
        ("plans:section_edit", "section", False),
        ("plans:section_status", "section", False),
        ("plans:target_create", "section", False),
        ("plans:target_edit", "target", False),
        ("plans:target_status", "target", False),
        ("plans:target_achievement_override", "target", False),
        ("plans:target_metrics", "target", False),
        ("plans:target_history", "target", False),
        ("notes:note_detail", "note", False),
        ("notes:note_summary", "note", False),
        ("notes:note_cancel", "note", False),
        ("events:event_edit", "event", True),
        ("events:meeting_update", "event", True),
        ("communications:send_reminder_preview", "event", True),
        ("events:alert_recommend_cancel", "alert", False),
    ]

    def test_worker_opens_own_programs_records_only(self):
        # Sharing between programs never opens records to an outsider.
        for sharing in ("consent", "restrict"):
            self._share(sharing)
            self.client.force_login(self.worker)
            for name, key, with_client in self.STAFF_PAGES:
                with self.subTest(page=name, sharing=sharing):
                    own = self.client.get(self._url(name, self.mine, key, with_client))
                    self.assertIn(own.status_code, (200, 302))
                    theirs = self.client.get(self._url(name, self.theirs, key, with_client))
                    self.assertEqual(theirs.status_code, 403)
                    self.assertNotContains(theirs, "Private", status_code=403)

    def test_worker_cannot_change_another_programs_goal(self):
        self.client.force_login(self.worker)
        for name, key in (("plans:target_edit", "target"), ("plans:section_edit", "section")):
            response = self.client.post(self._url(name, self.theirs, key), {"name": "Changed"})
            self.assertEqual(response.status_code, 403)
        response = self.client.post(self._url("plans:confirm_metric_review", self.theirs, "ptm"))
        self.assertEqual(response.status_code, 403)
        response = self.client.post(
            self._url("events:meeting_status_update", self.theirs, "event"), {"status": "cancelled"})
        self.assertEqual(response.status_code, 403)
        self.theirs["target"].refresh_from_db()
        self.assertEqual(self.theirs["target"].name, "Private goal")

    def test_manager_acts_only_on_own_programs_alerts_and_notes(self):
        self.client.force_login(self.manager)
        for name, key in (
            ("events:alert_cancel", "alert"),
            ("events:alert_recommendation_review", "recommendation"),
            ("notes:note_cancel", "note"),
        ):
            with self.subTest(page=name):
                self.assertEqual(self.client.get(self._url(name, self.mine, key)).status_code, 200)
                self.assertEqual(self.client.get(self._url(name, self.theirs, key)).status_code, 403)

    def test_role_in_the_records_own_program_decides(self):
        """Being a manager elsewhere gives no manager rights over this record."""
        UserProgramRole.objects.create(user=self.manager, program=self.other, role="staff")
        self.client.force_login(self.manager)
        session = self.client.session
        session["active_program_id"] = self.other.pk
        session.save()
        response = self.client.get(self._url("events:alert_cancel", self.theirs, "alert"))
        self.assertEqual(response.status_code, 403)

    def test_worker_in_both_programs_opens_both(self):
        self.client.force_login(self.both)
        session = self.client.session
        session["active_program_id"] = self.other.pk
        session.save()
        for records in (self.mine, self.theirs):
            response = self.client.get(self._url("plans:target_edit", records, "target"))
            self.assertEqual(response.status_code, 200)

    # --- pages about one client ---

    def test_pages_about_the_client_show_own_programs_only(self):
        self.client.force_login(self.manager)
        for name in (
            "clients:client_detail", "plans:plan_view", "notes:note_list",
            "notes:qualitative_summary", "events:event_list", "reports:client_analysis",
            "reports:client_insights", "clients:client_transfer",
            "communications:client_messages",
        ):
            with self.subTest(page=name):
                response = self.client.get(reverse(name, args=[self.person.pk]))
                self.assertEqual(response.status_code, 200)
                self.assertNotContains(response, "Private")

    def test_goal_suggestions_and_new_goal_page(self):
        self.client.force_login(self.worker)
        for name in ("plans:goal_name_suggestions", "plans:goal_create", "plans:section_create"):
            with self.subTest(page=name):
                response = self.client.get(reverse(name, args=[self.person.pk]))
                self.assertEqual(response.status_code, 200)
                self.assertNotContains(response, "Private")
        response = self.client.get(reverse("plans:goal_name_suggestions", args=[self.person.pk]))
        self.assertContains(response, "Own goal")

    def test_new_plan_work_is_filed_under_the_workers_program(self):
        # The other program was enrolled first, so "first enrolment" is wrong.
        ClientProgramEnrolment.objects.filter(program=self.own).delete()
        ClientProgramEnrolment.objects.create(
            client_file=self.person, program=self.own, status="active")
        self.client.force_login(self.worker)
        self.client.post(
            reverse("plans:section_create", args=[self.person.pk]),
            {"name": "Fresh section", "program": self.other.pk, "sort_order": 0})
        self.assertFalse(PlanSection.objects.filter(name="Fresh section").exists())
        self.client.post(
            reverse("plans:section_create", args=[self.person.pk]),
            {"name": "Fresh section", "sort_order": 0})
        self.assertEqual(PlanSection.objects.get(name="Fresh section").program, self.own)
        self.client.post(reverse("plans:goal_create", args=[self.person.pk]), {
            "name": "Fresh goal", "section_choice": "new", "new_section_name": "Goal section"})
        self.assertEqual(PlanSection.objects.get(name="Goal section").program, self.own)

    def test_editing_a_section_keeps_its_program(self):
        self.client.force_login(self.worker)
        self.client.post(
            self._url("plans:section_edit", self.mine, "section"), {"name": "Renamed", "sort_order": 0})
        section = self.mine["section"]
        section.refresh_from_db()
        self.assertEqual((section.name, section.program), ("Renamed", self.own))

    def test_new_records_follow_the_program_on_screen(self):
        self.client.force_login(self.both)
        for program in (self.own, self.other):
            session = self.client.session
            session["active_program_id"] = program.pk
            session.save()
            self.client.post(
                reverse("events:alert_create", args=[self.person.pk]),
                {"content": f"New for {program.pk}"})
            self.assertEqual(Alert.objects.order_by("-pk").first().author_program, program)

    def test_counts_leave_out_other_programs(self):
        counts = get_client_tab_counts(self.person, {self.own.pk})
        self.assertEqual(
            (counts["notes_count"], counts["events_count"], counts["targets_count"]), (1, 2, 1))
        self.assertEqual(
            _compute_auto_calc_values(self.person, {self.own.pk}), {"session_count": 1})
        ProgressNote.objects.filter(pk=self.mine["note"].pk).delete()
        Meeting.objects.filter(event=self.mine["event"]).delete()
        self.assertIsNone(
            _get_last_contact_dates([self.person.pk], {self.own.pk})[self.person.pk])

    # --- messages ---

    def test_message_for_any_worker_reaches_only_that_team(self):
        self.assertEqual(
            list(StaffMessage.objects.visible_to(self.worker)), [self.mine["message"]])
        self.client.force_login(self.worker)
        self.client.post(reverse(
            "communications:mark_message_read",
            args=[self.person.pk, self.theirs["message"].pk]))
        self.theirs["message"].refresh_from_db()
        self.assertEqual(self.theirs["message"].status, "unread")

    def test_message_to_a_named_worker_reaches_them(self):
        self.theirs["message"].for_user = self.worker
        self.theirs["message"].save()
        self.assertEqual(StaffMessage.objects.visible_to(self.worker).count(), 2)

    def test_front_desk_in_several_programs_chooses_the_team(self):
        desk = self._user("desk", (self.own, "receptionist"), (self.other, "receptionist"))
        self.client.force_login(desk)
        session = self.client.session
        session["active_program_id"] = self.own.pk
        session.save()
        url = reverse("communications:leave_message", args=[self.person.pk])
        self.assertContains(self.client.get(url), 'name="team"')
        self.client.post(url, {"message": "Called", "team": self.other.pk})
        self.assertEqual(StaffMessage.objects.order_by("-pk").first().author_program, self.other)
        self.client.post(url, {"message": "Called again"})
        self.assertEqual(StaffMessage.objects.order_by("-pk").first().author_program, self.own)

        self.client.force_login(self.worker)
        self.assertNotContains(self.client.get(url), 'name="team"')
        stranger = Program.objects.create(name="Elsewhere")
        self.client.post(url, {"message": "Forged", "team": stranger.pk})
        self.assertFalse(StaffMessage.objects.filter(author_program=stranger).exists())

    # --- exports and reports ---

    def test_individual_export_holds_own_programs_only(self):
        everything = [group for group, _label, _builder in person_export.GROUPS]
        sections = person_export.collect(self.person, self.manager, everything)
        about = person_export.coverage(self.person, self.manager, everything, sections)
        text = person_export.to_json(sections, about, "manager")
        self.assertNotIn(self.other.name, text)
        self.assertIn("Own goal", text)
        self.assertNotIn("Private", text)

    def test_insights_count_only_the_programs_own_notes(self):
        self.assertEqual(get_structured_insights(program=self.own)["note_count"], 1)
        self.assertEqual(
            get_structured_insights(client_file=self.person, program_ids={self.own.pk})["note_count"], 1)

    def test_program_report_leaves_out_other_programs_scores(self):
        mine = MetricValue.objects.get(progress_note_target__plan_target=self.mine["target"])
        MetricValue.objects.filter(pk=mine.pk).delete()
        self.client.force_login(self.manager)
        form = {
            "program": self.own.pk, "metrics": [self.metric.pk], "format": "csv",
            "period": str(get_current_fiscal_year()),
            "recipient": "Self — for my own records", "recipient_reason": "Test",
        }
        response = self.client.post(reverse("reports:export_form"), {**form, "preview": "1"})
        self.assertEqual(response.context["outcomes"], [])
        self.assertEqual(response.context["rows"], [])

    def test_agency_switch_off_does_not_hide_a_workers_only_program(self):
        FeatureToggle.objects.update_or_create(
            feature_key="cross_program_note_sharing", defaults={"is_enabled": False})
        cache.clear()
        self.client.force_login(self.worker)
        response = self.client.get(self._url("notes:note_detail", self.mine, "note"))
        self.assertContains(response, "Own")
