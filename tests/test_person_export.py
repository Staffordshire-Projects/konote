""" "Export All Data" holds everything, alike in every format, and says what it leaves out."""
import csv
import io
import json

from django.test import TestCase
from django.utils import timezone

from apps.auth_app.constants import ROLE_PROGRAM_MANAGER
from apps.auth_app.models import User
from apps.circles.models import Circle, CircleMembership
from apps.clients.models import (
    ClientDetailValue, ClientFile, ClientProgramEnrolment, ConsentEvent,
    CustomFieldDefinition, CustomFieldGroup,
)
from apps.communications.models import Communication, StaffMessage
from apps.events.models import Alert, Event
from apps.groups.models import (
    Group, GroupMembership, GroupSession, GroupSessionAttendance, GroupSessionHighlight,
)
from apps.notes.models import MetricValue, ProgressNote, ProgressNoteTarget
from apps.plans.models import MetricDefinition, PlanSection, PlanTarget
from apps.portal.models import (
    CorrectionRequest, ParticipantJournalEntry, ParticipantMessage, ParticipantUser,
    StaffPortalNote,
)
from apps.programs.models import Program, UserProgramRole
from apps.registration.models import RegistrationLink, RegistrationSubmission
from apps.reports import person_export
from apps.surveys.models import (
    Survey, SurveyAnswer, SurveyQuestion, SurveyResponse, SurveySection,
)

EVERYTHING = [group for group, _label, _builder in person_export.GROUPS]

# Records linked to a participant that the file holds, and those it does not.
EXPORTED = {
    "ConsentEvent", "ServiceEpisode", "ClientDetailValue", "PlanSection", "PlanTarget",
    "ProgressNote", "Event", "Alert", "RegistrationSubmission", "GroupMembership",
    "CircleMembership", "ParticipantMessage", "StaffPortalNote", "CorrectionRequest",
    "Communication", "StaffMessage", "SurveyResponse",
}
LEFT_OUT = {
    # access, safety and deletion settings, and the log of requests
    "AccessGrant", "ClientAccessBlock", "DvFlagRemovalRequest", "ErasureRequest", "ClientMerge",
    "DataAccessRequest",
    # drafts, and what only the participant may read
    "NoteDraft", "ParticipantJournalEntry",
    # portal sign-in and links, and requests whose answers are in the note or survey
    "ParticipantUser", "PortalInvite", "ClientResourceLink", "PortalAllianceRequest",
    "SurveyAssignment",
}


class PersonExportTest(TestCase):
    databases = {"default", "audit"}

    def setUp(self):
        self.program = Program.objects.create(name="Drop-in", service_model="both")
        self.manager = User.objects.create_user(
            username="manager", password="testpass123", display_name="Manager")
        UserProgramRole.objects.create(
            user=self.manager, program=self.program, role=ROLE_PROGRAM_MANAGER)
        self.person = ClientFile(
            first_name="Ana", last_name="Test", status="active", consent_given_at=timezone.now())
        self.person.phone, self.person.email = "613-555-0199", "ana@example.org"
        self.person.save()
        ClientProgramEnrolment.objects.create(
            client_file=self.person, program=self.program, status="active")

    def fill(self):
        """Give the person one record of every kind. Return the words to look for."""
        person, program, manager = self.person, self.program, self.manager
        today = timezone.localdate()
        ConsentEvent.objects.create(
            client_file=person, event_type="granted", event_date=today, notes="w-consent")
        section = PlanSection.objects.create(client_file=person, program=program, name="w-section")
        goal = PlanTarget.objects.create(
            client_file=person, plan_section=section, name="w-goal", description="w-description",
            client_goal="w-own-goal-words", action_steps="w-steps")
        note = ProgressNote.objects.create(
            client_file=person, author=manager, author_program=program, note_type="full",
            notes_text="w-note", summary="w-summary", participant_reflection="w-reflection",
            participant_suggestion="w-suggestion")
        ProgressNote.objects.create(
            client_file=person, author=manager, author_program=program, note_type="quick",
            status="cancelled", notes_text="w-cancelled-note", status_reason="w-cancel-reason")
        entry = ProgressNoteTarget.objects.create(
            progress_note=note, plan_target=goal, notes="w-goal-note", client_words="w-words")
        metric = MetricDefinition.objects.create(
            name="w-measure", definition="x", category="custom")
        MetricValue.objects.create(progress_note_target=entry, metric_def=metric, value="w-value")
        Event.objects.create(
            client_file=person, author_program=program, start_timestamp=timezone.now(),
            title="w-event", description="w-event-description")
        Alert.objects.create(
            client_file=person, author=manager, author_program=program, content="w-alert")
        group = Group.objects.create(name="w-group", program=program, group_type="group")
        member = GroupMembership.objects.create(group=group, client_file=person)
        session = GroupSession.objects.create(group=group, session_date=today)
        GroupSessionAttendance.objects.create(group_session=session, membership=member)
        GroupSessionHighlight.objects.create(
            group_session=session, membership=member, notes="w-highlight")
        GroupMembership.objects.create(group=group, member_name="Somebody Else")
        circle = Circle.objects.create(name="w-circle")
        CircleMembership.objects.create(
            circle=circle, client_file=person, relationship_label="w-relationship")
        Communication.objects.create(
            client_file=person, direction="inbound", channel="phone", logged_by=manager,
            author_program=program, subject="w-subject", content="w-contact")
        StaffMessage.objects.create(
            client_file=person, left_by=manager, author_program=program, content="w-message")
        account = ParticipantUser.objects.create_participant(
            email="ana@example.org", client_file=person, display_name="Ana", password="x")
        ParticipantMessage.objects.create(
            participant_user=account, client_file=person, message_type="general",
            content="w-portal-message")
        StaffPortalNote.objects.create(
            client_file=person, from_user=manager, content="w-portal-note")
        CorrectionRequest.objects.create(
            participant_user=account, client_file=person, data_type="goal", object_id=goal.pk,
            description="w-correction", staff_response="w-response")
        ParticipantJournalEntry.objects.create(
            participant_user=account, client_file=person, content="private-journal")
        fields = CustomFieldGroup.objects.create(title="Other")
        question = CustomFieldDefinition.objects.create(group=fields, name="w-field")
        answer = ClientDetailValue(client_file=person, field_def=question)
        answer.set_value("w-field-answer")
        answer.save()
        form = RegistrationLink.objects.create(
            program=program, title="w-form", created_by=manager)
        submission = RegistrationSubmission(
            registration_link=form, client_file=person, first_name="w-form-name", last_name="x",
            status="approved")
        submission.field_values = {str(question.pk): "w-form-answer"}
        submission.save()
        survey = Survey.objects.create(name="w-survey", created_by=manager)
        part = SurveySection.objects.create(survey=survey, title="Part")
        asked = SurveyQuestion.objects.create(
            section=part, question_text="w-question", question_type="short_text")
        response = SurveyResponse.objects.create(
            survey=survey, client_file=person, channel="staff_entered")
        SurveyAnswer.objects.create(response=response, question=asked, value="w-survey-answer")
        return """
            613-555-0199 ana@example.org w-consent w-section w-goal w-description
            w-own-goal-words w-steps w-note w-summary w-reflection w-suggestion w-cancelled-note
            w-cancel-reason w-goal-note w-words w-measure w-value w-event w-event-description
            w-alert w-group w-highlight w-circle w-relationship w-subject w-contact w-message
            w-portal-message w-portal-note w-correction w-response w-field w-field-answer w-form
            w-form-name w-form-answer w-survey w-question w-survey-answer""".split()

    def files(self, include=EVERYTHING):
        sections = person_export.collect(self.person, self.manager, include)
        about = person_export.coverage(self.person, self.manager, include, sections)
        return {
            "csv": person_export.to_csv(sections, about),
            "json": person_export.to_json(sections, about, "Manager"),
            "pdf": person_export.to_html(self.person, sections, about, "Manager"),
        }

    def test_every_format_holds_every_record(self):
        words = self.fill()
        for name, text in self.files().items():
            with self.subTest(name):
                self.assertEqual([word for word in words if word not in text], [])
                self.assertNotIn("private-journal", text)
                self.assertNotIn("Somebody Else", text)

    def test_records_are_listed_once_and_empty_kinds_are_named(self):
        self.fill()
        other = Program.objects.create(name="Second")
        UserProgramRole.objects.create(
            user=self.manager, program=other, role=ROLE_PROGRAM_MANAGER)
        ClientProgramEnrolment.objects.create(
            client_file=self.person, program=other, status="active")
        data = json.loads(self.files()["json"])["client"]
        self.assertEqual(len(data["programs"]), 2)
        self.assertEqual(len(data["notes"]), 2)
        self.assertEqual(len(data["measures"]), 1)

        # Working in the second program, the file holds that program's part only
        sections = person_export.collect(self.person, self.manager, EVERYTHING, {other.pk})
        text = person_export.to_json(sections, [], "Manager")
        self.assertIn("Second", text)
        for word in ("Drop-in", "w-note", "w-alert", "w-message", "w-group", "w-form"):
            self.assertNotIn(word, text)

    def test_empty_file_says_nothing_is_recorded(self):
        files = self.files()
        self.assertEqual(json.loads(files["json"])["client"]["alerts"], [])
        for text in files.values():
            self.assertIn("Nothing is recorded under", text)

    def test_unticked_groups_are_named(self):
        self.fill()
        text = self.files(["plans"])["csv"]
        self.assertNotIn("w-alert", text)
        self.assertIn("Left out by the person who made this file", text)
        self.assertIn("contact log", text)

    def test_formulas_are_defused_everywhere_in_the_spreadsheet(self):
        ProgressNote.objects.create(
            client_file=self.person, author=self.manager, author_program=self.program,
            note_type="quick", notes_text="=1+1")
        cells = [cell for row in csv.reader(io.StringIO(self.files()["csv"])) for cell in row]
        self.assertNotIn("=1+1", cells)
        self.assertIn("\t=1+1", cells)

    def test_every_linked_record_is_exported_or_known_to_be_left_out(self):
        """Fails when a new kind of record is linked to participants.

        Add it to person_export.py, or to LEFT_OUT here and to coverage().
        """
        linked = {r.related_model.__name__ for r in ClientFile._meta.related_objects}
        self.assertEqual(linked, EXPORTED | LEFT_OUT)
