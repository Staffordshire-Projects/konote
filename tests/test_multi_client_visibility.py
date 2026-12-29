"""Pages that cover several clients or programs show only what the user may open."""
from datetime import date, timedelta

from cryptography.fernet import Fernet
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

import konote.encryption as enc_module
from apps.auth_app.models import User
from apps.clients.models import ClientAccessBlock, ClientFile, ClientProgramEnrolment
from apps.communications.models import StaffMessage
from apps.events.forms import EventForm
from apps.events.models import Alert, Event, EventType, Meeting
from apps.groups.models import Group, GroupMembership, GroupSession, GroupSessionAttendance
from apps.notes.models import ProgressNote, ProgressNoteTarget
from apps.plans.models import PlanSection, PlanTarget
from apps.programs.models import Program, UserProgramRole
from apps.reports.insights import collect_quotes
from apps.reports.session_report import generate_session_report

TEST_KEY = Fernet.generate_key().decode()
QUOTE = "I really want the people in this other program to hear every word of this"


@override_settings(FIELD_ENCRYPTION_KEY=TEST_KEY)
class MultiClientVisibilityTest(TestCase):
    databases = {"default", "audit"}

    def setUp(self):
        enc_module._fernet = None
        cache.clear()
        self.own = Program.objects.create(name="Family", service_model="both")
        self.other = Program.objects.create(name="Private Program", is_confidential=True)
        self.worker = self._user("worker", self.own, "staff")
        self.other_worker = self._user("other", self.other, "staff")
        self.manager = self._user("manager", self.own, "program_manager")

        self.shared = self._client("Shared", "Person", self.own, self.other)
        self.outside = self._client("Outside", "Person", self.other)
        self.blocked = self._client("Blocked", "Person", self.own)
        ClientAccessBlock.objects.create(
            user=self.worker, client_file=self.blocked, reason="test",
            created_by=self.manager,
        )
        self.group = Group.objects.create(name="Tuesday", program=self.own, group_type="group")
        self.client.force_login(self.worker)

    def tearDown(self):
        enc_module._fernet = None
        cache.clear()

    def _user(self, name, program, role):
        user = User.objects.create_user(username=name, password="testpass123", display_name=name)
        UserProgramRole.objects.create(user=user, program=program, role=role)
        return user

    def _client(self, first, last, *programs):
        client = ClientFile()
        client.first_name, client.last_name, client.status = first, last, "active"
        client.save()
        for program in programs:
            ClientProgramEnrolment.objects.create(client_file=client, program=program, status="active")
        return client

    def _note(self, client, program, author, **fields):
        note = ProgressNote(client_file=client, author=author, author_program=program, note_type="full")
        for key, value in fields.items():
            setattr(note, key, value)
        note.save()
        return note

    def _goal(self, client, program, name):
        section = PlanSection.objects.create(client_file=client, name=f"{name} section", program=program)
        target = PlanTarget(plan_section=section, client_file=client)
        target.name = name
        target.save()
        return target

    # --- access blocks ---

    def test_blocked_client_left_out_of_lists_and_search(self):
        for url in (
            reverse("clients:client_list"),
            reverse("clients:client_list") + "?q=blocked",
            reverse("clients:client_search") + "?q=person",
        ):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200)
            self.assertNotContains(response, "Blocked Person", msg_prefix=url)
        self.client.force_login(self.manager)
        self.assertContains(self.client.get(reverse("clients:client_list")), "Blocked Person")

    def test_blocked_client_left_out_of_home_page(self):
        alert = Alert(client_file=self.blocked, author=self.manager, author_program=self.own)
        alert.content = "Safety detail"
        alert.save()
        self._note(self.blocked, self.own, self.worker, follow_up_date=date.today())
        session = self.client.session
        session["recent_clients"] = [self.blocked.pk, self.outside.pk, self.shared.pk]
        session.save()
        response = self.client.get(reverse("home"))
        self.assertContains(response, "Shared Person")
        for text in ("Blocked Person", "Safety detail", "Outside Person"):
            self.assertNotContains(response, text)

    def test_blocked_client_left_out_of_messages(self):
        for client, text in ((self.blocked, "Hidden text"), (self.shared, "Visible text")):
            message = StaffMessage(client_file=client, left_by=self.manager, author_program=self.own)
            message.content = text
            message.save()
        response = self.client.get(reverse("communications:my_messages"))
        self.assertContains(response, "Visible text")
        self.assertNotContains(response, "Hidden text")
        self.assertEqual(StaffMessage.objects.visible_to(self.worker).count(), 1)
        self.assertEqual(StaffMessage.objects.visible_to(self.manager).count(), 2)

    def test_blocked_client_left_out_of_meetings_and_groups(self):
        event = Event.objects.create(
            client_file=self.blocked, start_timestamp=timezone.now() + timedelta(days=1),
        )
        meeting = Meeting.objects.create(event=event, status="scheduled")
        meeting.attendees.add(self.worker, self.manager)
        for client in (self.blocked, self.shared):
            GroupMembership.objects.create(group=self.group, client_file=client)
        GroupMembership.objects.create(group=self.group, member_name="Named Guest")
        session = GroupSession.objects.create(
            group=self.group, session_date=timezone.localdate(), facilitator=self.manager,
        )
        for member in self.group.memberships.all():
            GroupSessionAttendance.objects.create(group_session=session, membership=member, present=True)

        self.assertEqual(len(self.client.get(reverse("events:meeting_list")).context["upcoming_meetings"]), 0)
        for name in ("group_detail", "session_log", "attendance_report"):
            response = self.client.get(reverse(f"groups:{name}", args=[self.group.pk]))
            self.assertContains(response, "Shared Person", msg_prefix=name)
            self.assertContains(response, "Named Guest", msg_prefix=name)
            self.assertNotContains(response, "Blocked Person", msg_prefix=name)

    # --- other programs ---

    def test_search_shows_only_own_programs(self):
        url = reverse("clients:client_search")
        response = self.client.get(url, {"q": "shared"})
        self.assertContains(response, "Shared Person")
        self.assertNotContains(response, "Private Program")
        self.assertNotContains(self.client.get(url, {"program": self.other.pk}), "Shared Person")

    def test_group_offers_only_clients_the_worker_can_open(self):
        url = reverse("groups:membership_add", args=[self.group.pk])
        response = self.client.get(url)
        self.assertContains(response, "Shared Person")
        for name in ("Outside Person", "Blocked Person"):
            self.assertNotContains(response, name)
        for client in (self.outside, self.blocked):
            response = self.client.post(url, {"client_file": client.pk, "role": "member"})
            self.assertEqual(response.status_code, 404)
        self.client.post(url, {"client_file": self.shared.pk, "role": "member"})
        self.assertEqual(list(self.group.memberships.values_list("client_file", flat=True)), [self.shared.pk])

    def test_event_form_does_not_list_notes(self):
        self.assertNotIn("related_note", EventForm().fields)

    def test_editing_an_event_keeps_its_existing_note_link(self):
        note = self._note(self.shared, self.own, self.worker)
        event = Event.objects.create(
            client_file=self.shared, author_program=self.own, related_note=note,
            event_type=EventType.objects.create(name="Visit"), start_timestamp=timezone.now(),
        )
        form = EventForm({"title": "New", "start_timestamp": "2026-01-01T10:00", "event_type": event.event_type_id}, instance=event)
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        event.refresh_from_db()
        self.assertEqual(event.related_note, note)

    def test_note_form_offers_only_own_goals(self):
        self._goal(self.shared, self.own, "Own goal")
        self._goal(self.shared, self.other, "Private goal")
        self.shared.consent_given_at = timezone.now()
        self.shared.save()
        response = self.client.get(reverse("notes:note_create", args=[self.shared.pk]))
        self.assertContains(response, "Own goal")
        self.assertNotContains(response, "Private goal")

    def test_visit_report_counts_only_this_programs_sessions(self):
        self._note(self.shared, self.own, self.worker)
        self._note(self.shared, self.other, self.other_worker)
        today = timezone.localdate()
        report = generate_session_report(self.own, today - timedelta(days=1), today + timedelta(days=1))
        self.assertEqual(len(report["sessions"]), 1)
        self.assertEqual(report["sessions"][0]["provider"], "worker")

    @override_settings(DEMO_MODE=True)  # skips the minimum-participants gate
    def test_quotes_come_only_from_this_program(self):
        for program, author, word in (
            (self.own, self.worker, "Own"), (self.other, self.other_worker, "Private"),
        ):
            note = self._note(self.shared, program, author, participant_reflection=f"{word} reflection {QUOTE}")
            entry = ProgressNoteTarget(
                progress_note=note, plan_target=self._goal(self.shared, program, f"{word} goal"),
            )
            entry.client_words = f"{word} words {QUOTE}"
            entry.save()
        for quotes in (
            collect_quotes(program=self.own),
            collect_quotes(client_file=self.shared, program_ids={self.own.pk}),
        ):
            self.assertEqual(
                sorted(q["text"].split()[0] for q in quotes), ["Own", "Own"],
            )

    def test_client_pdf_leaves_out_other_programs(self):
        from unittest import mock

        from django.http import HttpResponse

        for program, author, word in (
            (self.own, self.worker, "Own"), (self.other, self.other_worker, "Private"),
        ):
            self._goal(self.shared, program, f"{word} goal")
            self._note(self.shared, program, author)
            Event.objects.create(
                client_file=self.shared, author_program=program, start_timestamp=timezone.now(),
            )
        with mock.patch("apps.reports.pdf_views.is_pdf_available", return_value=True), \
                mock.patch("apps.reports.pdf_views.render_pdf", return_value=HttpResponse()) as render:
            self.client.get(reverse("reports:client_progress_pdf", args=[self.shared.pk]))
        context = render.call_args.args[1]
        self.assertEqual([e.program for e in context["enrolments"]], [self.own])
        self.assertEqual([s.program for s in context["sections"]], [self.own])
        self.assertEqual([n.author_program for n in context["notes"]], [self.own])
        self.assertEqual([e.author_program for e in context["events"]], [self.own])


@override_settings(FIELD_ENCRYPTION_KEY=TEST_KEY)
class RadioChoicesSubmitTest(TestCase):
    """The choices drawn by hand in templates must carry real values."""

    databases = {"default", "audit"}

    def setUp(self):
        enc_module._fernet = None
        cache.clear()
        self.program = Program.objects.create(name="Family", service_model="both")
        self.manager = User.objects.create_user(username="pm", password="testpass123", display_name="PM")
        UserProgramRole.objects.create(user=self.manager, program=self.program, role="program_manager")
        self.client.force_login(self.manager)

    def tearDown(self):
        enc_module._fernet = None

    def test_group_form_creates_a_group_without_asking_its_type(self):
        url = reverse("groups:group_create")
        self.assertNotContains(self.client.get(url), "group_type")
        self.client.post(url, {"name": "Team A", "program": self.program.pk})
        group = Group.objects.get(name="Team A")
        edit = self.client.get(reverse("groups:group_edit", args=[group.pk]))
        self.assertContains(edit, "Team A")
        self.assertEqual(group.group_type, "group")

    def test_a_group_needs_a_program(self):
        self.client.post(reverse("groups:group_create"), {"name": "Nobody can open this"})
        self.assertFalse(Group.objects.exists())

    def test_edit_button_only_for_those_who_can_edit(self):
        group = Group.objects.create(name="Team B", program=self.program, group_type="group")
        page = reverse("groups:group_detail", args=[group.pk])
        edit = reverse("groups:group_edit", args=[group.pk])
        self.assertContains(self.client.get(page), edit)
        worker = User.objects.create_user(username="dw", password="testpass123", display_name="DW")
        UserProgramRole.objects.create(user=worker, program=self.program, role="staff")
        self.client.force_login(worker)
        self.assertNotContains(self.client.get(page), edit)

    def test_no_template_uses_a_radio_attribute_django_lacks(self):
        """Django ignores unknown template names, so the page fails silently."""
        from pathlib import Path

        from django.conf import settings

        for path in (Path(settings.BASE_DIR) / "templates").rglob("*.html"):
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("radio.choice_value", text, path)
            self.assertNotIn("radio.is_checked", text, path)
