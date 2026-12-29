"""Everyday work: reminders, group sessions and the home page."""
from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.audit.models import AuditLog
from apps.auth_app.constants import ROLE_RECEPTIONIST, ROLE_STAFF
from apps.auth_app.models import User
from apps.clients.models import ClientFile, ClientProgramEnrolment
from apps.groups.models import (
    Group, GroupMembership, GroupSession, GroupSessionAttendance, GroupSessionHighlight,
)
from apps.notes.forms import AssessmentNoteForm, FullNoteForm
from apps.notes.models import ProgressNote
from apps.programs.models import Program, UserProgramRole


class DailyUseBase(TestCase):
    databases = {"default", "audit"}

    def setUp(self):
        self.program = Program.objects.create(name="Drop-in", service_model="both")
        self.staff = self.person("staff", ROLE_STAFF)
        self.today = timezone.localdate()
        self.client.force_login(self.staff)

    def person(self, username, role, program=None):
        user = User.objects.create_user(username=username, password="testpass123")
        UserProgramRole.objects.create(
            user=user, program=program or self.program, role=role, status="active")
        return user

    def participant(self, first_name):
        client = ClientFile.objects.create(
            first_name=first_name, last_name="Test", status="active",
            consent_given_at=timezone.now(), consent_type="written")
        ClientProgramEnrolment.objects.create(
            client_file=client, program=self.program, status="active")
        return client


class ReminderTest(DailyUseBase):
    def setUp(self):
        super().setUp()
        self.participant_file = self.participant("Ana")
        self.reminder = ProgressNote.objects.create(
            client_file=self.participant_file, author=self.staff, author_program=self.program,
            note_type="quick", interaction_type="phone", notes_text="Call about housing",
            follow_up_date=self.today - timedelta(days=1))

    def done(self):
        return self.client.post(reverse("notes:follow_up_done", args=[self.reminder.pk]))

    def test_another_note_leaves_the_reminder_open(self):
        response = self.client.post(
            reverse("notes:quick_note_create", args=[self.participant_file.pk]),
            {"interaction_type": "session", "notes_text": "Something else",
             "consent_confirmed": "on"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(ProgressNote.objects.count(), 2)
        self.reminder.refresh_from_db()
        self.assertIsNone(self.reminder.follow_up_completed_at)

    def test_done_closes_it_and_takes_it_off_the_home_page(self):
        url = reverse("notes:follow_up_done", args=[self.reminder.pk])
        self.assertContains(self.client.get(reverse("home")), url)
        self.assertRedirects(self.done(), reverse("home"))
        self.reminder.refresh_from_db()
        self.assertIsNotNone(self.reminder.follow_up_completed_at)
        self.assertNotContains(self.client.get(reverse("home")), url)

    def test_only_the_author_can_close_it(self):
        self.client.force_login(self.person("other", ROLE_STAFF))
        self.assertEqual(self.done().status_code, 404)
        self.reminder.refresh_from_db()
        self.assertIsNone(self.reminder.follow_up_completed_at)

    def test_following_a_link_does_not_close_it(self):
        url = reverse("notes:follow_up_done", args=[self.reminder.pk])
        self.assertEqual(self.client.get(url).status_code, 405)

    def test_home_counts_every_reminder_not_only_the_ten_listed(self):
        for _ in range(11):
            ProgressNote.objects.create(
                client_file=self.participant_file, author=self.staff,
                author_program=self.program, note_type="quick", notes_text="x",
                follow_up_date=self.today)
        context = self.client.get(reverse("home")).context
        self.assertEqual(context["follow_up_count"], 12)
        self.assertEqual(len(context["pending_follow_ups"]), 10)


class NoteDateTest(TestCase):
    def test_future_dates_are_refused(self):
        tomorrow = str(timezone.localdate() + timedelta(days=1))
        for form_class in (FullNoteForm, AssessmentNoteForm):
            with self.subTest(form_class.__name__):
                self.assertIn("session_date", form_class({"session_date": tomorrow}).errors)
                today = form_class({"session_date": str(timezone.localdate())})
                self.assertNotIn("session_date", today.errors)


class GroupSessionTest(DailyUseBase):
    def setUp(self):
        super().setUp()
        self.group = Group.objects.create(
            name="Basketball", program=self.program, group_type="group")
        self.people = [self.participant(name) for name in ("Zoe", "Élie")]
        self.members = [
            GroupMembership.objects.create(group=self.group, client_file=person, role="member")
            for person in self.people
        ]
        self.url = reverse("groups:session_log", args=[self.group.pk])

    def sheet(self, present=(), date=None, **extra):
        return {
            "session_date": str(date or self.today), "group_vibe": "solid", "notes": "",
            **{f"present_{member.pk}": "on" for member in present}, **extra,
        }

    def saved(self, present=(), date=None):
        session = GroupSession.objects.create(
            group=self.group, session_date=date or self.today, facilitator=self.staff)
        for member in self.members:
            GroupSessionAttendance.objects.create(
                group_session=session, membership=member, present=member in present)
        return session

    def present(self, session):
        return set(session.attendance_records.filter(present=True).values_list(
            "membership_id", flat=True))

    def test_new_sheet_lists_people_by_name_all_ticked(self):
        response = self.client.get(self.url)
        rows = response.context["attendance_rows"]
        self.assertEqual([m.client_file.first_name for m, _, _ in rows], ["Élie", "Zoe"])
        self.assertTrue(all(present.value() for _, present, _ in rows))

    def test_future_session_is_refused(self):
        self.client.post(self.url, self.sheet(date=self.today + timedelta(days=1)))
        self.assertFalse(GroupSession.objects.exists())

    def test_mistakes_do_not_lose_the_ticks(self):
        response = self.client.post(
            self.url, self.sheet([self.members[1]], date=self.today + timedelta(days=1)))
        self.assertEqual(
            [bool(present.value()) for _, present, _ in response.context["attendance_rows"]],
            [True, False])

    def test_second_session_on_a_day_needs_a_yes(self):
        self.saved()
        self.assertContains(self.client.post(self.url, self.sheet()), "save_anyway")
        self.assertEqual(GroupSession.objects.count(), 1)
        self.client.post(self.url, self.sheet(save_anyway="on"))
        self.assertEqual(GroupSession.objects.count(), 2)

    def test_correcting_attendance(self):
        ana, zoe = self.members[1], self.members[0]
        session = self.saved([zoe])
        GroupSessionHighlight.objects.create(group_session=session, membership=zoe)
        url = reverse("groups:session_edit", args=[session.pk])
        rows = self.client.get(url).context["attendance_rows"]
        self.assertEqual([bool(p.value()) for _, p, _ in rows], [False, True])

        day_before = self.today - timedelta(days=1)
        self.assertEqual(
            self.client.post(url, self.sheet([ana], date=day_before)).status_code, 302)
        session = GroupSession.objects.get()
        self.assertEqual(session.session_date, day_before)
        self.assertEqual(self.present(session), {ana.pk})
        self.assertFalse(session.highlights.exists())
        entry = AuditLog.objects.using("audit").get(
            resource_type="group_session", old_values__has_key="present_membership_ids")
        self.assertEqual(entry.old_values["present_membership_ids"], [zoe.pk])
        self.assertEqual(entry.new_values["present_membership_ids"], [ana.pk])

    def test_someone_who_joined_later_is_not_marked_absent(self):
        session = self.saved(self.members)
        late = GroupMembership.objects.create(
            group=self.group, client_file=self.participant("Late"), role="member")
        url = reverse("groups:session_edit", args=[session.pk])
        self.client.post(url, self.sheet(self.members))
        self.assertFalse(session.attendance_records.filter(membership=late).exists())
        self.client.post(url, self.sheet([*self.members, late]))
        self.assertIn(late.pk, self.present(session))

    def test_someone_who_left_stays_on_the_old_sheet(self):
        session = self.saved(self.members)
        GroupMembership.objects.filter(pk=self.members[0].pk).update(status="inactive")
        rows = self.client.get(
            reverse("groups:session_edit", args=[session.pk])).context["attendance_rows"]
        self.assertEqual(len(rows), 2)
        self.assertEqual(len(self.client.get(self.url).context["attendance_rows"]), 1)

    def test_delete_asks_first_and_is_logged(self):
        session = self.saved(self.members)
        url = reverse("groups:session_delete", args=[session.pk])
        self.client.get(url)
        self.assertTrue(GroupSession.objects.exists())
        self.client.post(url)
        self.assertFalse(GroupSession.objects.exists())
        self.assertTrue(AuditLog.objects.using("audit").filter(
            resource_type="group_session", action="delete",
            old_values__has_key="present_membership_ids").exists())

    def test_only_staff_of_the_program_can_correct_or_delete(self):
        session = self.saved(self.members)
        elsewhere = Program.objects.create(name="Elsewhere", service_model="both")
        for user in (self.person("outsider", ROLE_STAFF, elsewhere),
                     self.person("desk", ROLE_RECEPTIONIST)):
            self.client.force_login(user)
            for name in ("session_edit", "session_delete"):
                with self.subTest(user=user.username, page=name):
                    response = self.client.post(
                        reverse(f"groups:{name}", args=[session.pk]), self.sheet())
                    self.assertEqual(response.status_code, 403)
        self.assertEqual(self.present(session), {m.pk for m in self.members})

    def test_people_seen_in_a_group_are_not_listed_as_not_seen(self):
        self.saved([self.members[0]])
        context = self.client.get(reverse("home")).context
        self.assertEqual(
            [entry["client"].pk for entry in context["needs_attention"]], [self.people[1].pk])
        self.assertEqual(context["needs_attention_count"], 1)
