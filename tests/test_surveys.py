"""Tests for the surveys app.

Run with:
    pytest tests/test_surveys.py -v
"""
from datetime import timedelta
from unittest.mock import patch

from cryptography.fernet import Fernet
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.admin_settings.models import FeatureToggle
from apps.auth_app.models import User
from apps.clients.models import ClientFile, ClientProgramEnrolment
from apps.portal.models import ParticipantUser
from apps.programs.models import Program, UserProgramRole
from apps.surveys.models import (
    Survey, SurveySection, SurveyQuestion,
    SurveyAssignment, SurveyResponse, SurveyAnswer, PartialAnswer,
    SurveyLink,
)
import konote.encryption as enc_module
from apps.auth_app.constants import ROLE_STAFF

TEST_KEY = Fernet.generate_key().decode()


@override_settings(FIELD_ENCRYPTION_KEY=TEST_KEY)
class SurveyModelTests(TestCase):
    """Test Survey, SurveySection, and SurveyQuestion creation."""

    databases = {"default", "audit"}

    def setUp(self):
        enc_module._fernet = None
        self.staff = User.objects.create_user(
            username="survey_staff",
            password="testpass123",
            display_name="Survey Staff",
        )

    def test_create_survey_with_sections_and_questions(self):
        survey = Survey.objects.create(
            name="Test Survey",
            name_fr="Sondage test",
            created_by=self.staff,
        )
        section = SurveySection.objects.create(
            survey=survey,
            title="About You",
            title_fr="À propos de vous",
            sort_order=1,
        )
        q1 = SurveyQuestion.objects.create(
            section=section,
            question_text="How are you?",
            question_text_fr="Comment allez-vous?",
            question_type="single_choice",
            sort_order=1,
            required=True,
            options_json=[
                {"value": "good", "label": "Good", "label_fr": "Bien", "score": 2},
                {"value": "ok", "label": "OK", "label_fr": "Correct", "score": 1},
                {"value": "bad", "label": "Bad", "label_fr": "Mal", "score": 0},
            ],
        )
        self.assertEqual(survey.sections.count(), 1)
        self.assertEqual(section.questions.count(), 1)
        self.assertEqual(q1.question_type, "single_choice")
        self.assertEqual(str(survey), "Test Survey")

    def test_survey_defaults(self):
        survey = Survey.objects.create(
            name="Defaults Test",
            created_by=self.staff,
        )
        self.assertEqual(survey.status, "draft")
        self.assertFalse(survey.is_anonymous)
        self.assertFalse(survey.show_scores_to_participant)
        self.assertTrue(survey.portal_visible)

    def test_section_with_page_break(self):
        survey = Survey.objects.create(name="Paged", created_by=self.staff)
        s1 = SurveySection.objects.create(
            survey=survey, title="Page 1", sort_order=1, page_break=False,
        )
        s2 = SurveySection.objects.create(
            survey=survey, title="Page 2", sort_order=2, page_break=True,
        )
        self.assertFalse(s1.page_break)
        self.assertTrue(s2.page_break)

    def test_question_types(self):
        survey = Survey.objects.create(name="Types", created_by=self.staff)
        section = SurveySection.objects.create(
            survey=survey, title="All Types", sort_order=1,
        )
        for qt in ["single_choice", "multiple_choice", "rating_scale",
                    "short_text", "long_text", "yes_no"]:
            q = SurveyQuestion.objects.create(
                section=section,
                question_text=f"Test {qt}",
                question_type=qt,
                sort_order=1,
            )
            self.assertEqual(q.question_type, qt)


@override_settings(FIELD_ENCRYPTION_KEY=TEST_KEY)
class SurveySectionFormTests(TestCase):
    """Test the section form."""

    databases = {"default", "audit"}

    def setUp(self):
        enc_module._fernet = None
        self.staff = User.objects.create_user(
            username="form_staff", password="testpass123",
            display_name="Form Staff",
        )
        self.survey = Survey.objects.create(name="Form Test", created_by=self.staff)
        self.s1 = SurveySection.objects.create(
            survey=self.survey, title="Section 1", sort_order=1,
        )
        self.trigger_q = SurveyQuestion.objects.create(
            section=self.s1, question_text="Has children?",
            question_type="yes_no", sort_order=1,
        )

    def test_form_does_not_offer_scoring_or_conditions(self):
        from apps.surveys.forms import SurveySectionForm
        form = SurveySectionForm(data={
            "title": "Plain",
            "sort_order": "1",
            "page_break": "",
        })
        self.assertTrue(form.is_valid(), form.errors)
        for name in ("scoring_method", "max_score", "condition_question", "condition_value"):
            self.assertNotIn(name, form.fields)


@override_settings(
    FIELD_ENCRYPTION_KEY=TEST_KEY,
    EMAIL_HASH_KEY="test-hash-key-for-surveys",
)
class AssignmentResponseModelTests(TestCase):
    """Test SurveyAssignment, SurveyResponse, SurveyAnswer, PartialAnswer."""

    databases = {"default", "audit"}

    def setUp(self):
        enc_module._fernet = None
        self.staff = User.objects.create_user(
            username="assign_staff", password="testpass123",
            display_name="Assign Staff",
        )
        self.survey = Survey.objects.create(name="Assignment Test", created_by=self.staff)
        self.section = SurveySection.objects.create(
            survey=self.survey, title="Section 1", sort_order=1,
        )
        self.question = SurveyQuestion.objects.create(
            section=self.section, question_text="Rate this",
            question_type="rating_scale", sort_order=1, min_value=1, max_value=5,
        )
        self.client_file = ClientFile.objects.create(
            record_id="SURV-001", status="active",
        )
        self.client_file.first_name = "Survey"
        self.client_file.last_name = "Participant"
        self.client_file.save()
        self.participant = ParticipantUser.objects.create_participant(
            email="survey@example.com",
            client_file=self.client_file,
            display_name="Survey P",
            password="testpass123",
        )

    def test_create_assignment(self):
        assignment = SurveyAssignment.objects.create(
            survey=self.survey,
            participant_user=self.participant,
            client_file=self.client_file,
            status="pending",
        )
        self.assertEqual(assignment.status, "pending")
        self.assertIsNone(assignment.triggered_by_rule)

    def test_assignment_status_flow(self):
        assignment = SurveyAssignment.objects.create(
            survey=self.survey,
            participant_user=self.participant,
            client_file=self.client_file,
            status="awaiting_approval",
        )
        assignment.status = "pending"
        assignment.save()
        assignment.status = "in_progress"
        assignment.save()
        assignment.status = "completed"
        assignment.save()
        self.assertEqual(assignment.status, "completed")

    def test_create_response_and_answer(self):
        assignment = SurveyAssignment.objects.create(
            survey=self.survey,
            participant_user=self.participant,
            client_file=self.client_file,
            status="completed",
        )
        response = SurveyResponse.objects.create(
            survey=self.survey,
            assignment=assignment,
            client_file=self.client_file,
            channel="portal",
        )
        answer = SurveyAnswer.objects.create(
            response=response,
            question=self.question,
            value="4",
            numeric_value=4,
        )
        self.assertEqual(response.answers.count(), 1)
        self.assertEqual(answer.numeric_value, 4)

    def test_partial_answer_upsert(self):
        assignment = SurveyAssignment.objects.create(
            survey=self.survey,
            participant_user=self.participant,
            client_file=self.client_file,
            status="in_progress",
        )
        pa, created = PartialAnswer.objects.update_or_create(
            assignment=assignment,
            question=self.question,
            defaults={"value_encrypted": b"test-encrypted-value"},
        )
        self.assertTrue(created)
        pa2, created2 = PartialAnswer.objects.update_or_create(
            assignment=assignment,
            question=self.question,
            defaults={"value_encrypted": b"updated-value"},
        )
        self.assertFalse(created2)
        self.assertEqual(pa.pk, pa2.pk)

    def test_partial_answer_value_property(self):
        """PartialAnswer.value encrypts on set, decrypts on get."""
        assignment = SurveyAssignment.objects.create(
            survey=self.survey,
            participant_user=self.participant,
            client_file=self.client_file,
            status="in_progress",
        )
        pa = PartialAnswer(assignment=assignment, question=self.question)
        pa.value = "test answer"
        pa.save()
        # Load fresh instance to verify roundtrip through DB
        pa_fresh = PartialAnswer.objects.get(pk=pa.pk)
        self.assertEqual(pa_fresh.value, "test answer")
        # Encrypted field should not be plain text or empty
        self.assertNotEqual(pa_fresh.value_encrypted, b"test answer")
        self.assertNotEqual(pa_fresh.value_encrypted, b"")

    def test_partial_answer_value_empty(self):
        """PartialAnswer.value handles empty string."""
        assignment = SurveyAssignment.objects.create(
            survey=self.survey,
            participant_user=self.participant,
            client_file=self.client_file,
            status="in_progress",
        )
        pa = PartialAnswer(assignment=assignment, question=self.question)
        pa.value = ""
        pa.save()
        pa_fresh = PartialAnswer.objects.get(pk=pa.pk)
        self.assertEqual(pa_fresh.value, "")

    def test_anonymous_response(self):
        """Anonymous survey responses have no client_file or assignment."""
        anon_survey = Survey.objects.create(
            name="Anon Survey", created_by=self.staff, is_anonymous=True,
        )
        response = SurveyResponse(
            survey=anon_survey,
            channel="link",
        )
        response.respondent_name_display = "Anonymous Person"
        response.save()
        self.assertIsNone(response.client_file)
        self.assertIsNone(response.assignment)
        self.assertEqual(response.respondent_name_display, "Anonymous Person")
        self.assertNotEqual(response._respondent_name_encrypted, b"Anonymous Person")

    def test_anonymous_link_forces_collect_name_off(self):
        """Anonymous surveys must never persist links that collect names."""
        anon_survey = Survey.objects.create(
            name="Anonymous Link Survey", created_by=self.staff, is_anonymous=True,
        )
        link = SurveyLink.objects.create(
            survey=anon_survey,
            created_by=self.staff,
            collect_name=True,
        )
        self.assertFalse(link.collect_name)


@override_settings(
    FIELD_ENCRYPTION_KEY=TEST_KEY,
    EMAIL_HASH_KEY="test-hash-key-for-autosave",
)
class PortalAutoSaveTests(TestCase):
    """Test auto-save of partial answers in the portal."""

    databases = {"default", "audit"}

    def setUp(self):
        enc_module._fernet = None
        from django.core.cache import cache
        cache.delete("feature_toggles")
        FeatureToggle.objects.update_or_create(
            feature_key="surveys",
            defaults={"is_enabled": True},
        )
        FeatureToggle.objects.update_or_create(
            feature_key="participant_portal",
            defaults={"is_enabled": True},
        )
        self.staff = User.objects.create_user(
            username="autosave_staff", password="testpass123",
            display_name="Autosave Staff",
        )
        self.survey = Survey.objects.create(
            name="Autosave Survey", status="active", created_by=self.staff,
        )
        self.section = SurveySection.objects.create(
            survey=self.survey, title="Section 1", sort_order=1,
        )
        self.q1 = SurveyQuestion.objects.create(
            section=self.section, question_text="Your name?",
            question_type="short_text", sort_order=1,
        )
        self.q2 = SurveyQuestion.objects.create(
            section=self.section, question_text="Rate us",
            question_type="rating_scale", sort_order=2,
            min_value=1, max_value=5,
        )
        self.client_file = ClientFile.objects.create(
            record_id="AUTO-001", status="active",
        )
        self.client_file.first_name = "Auto"
        self.client_file.last_name = "Save"
        self.client_file.save()
        self.participant = ParticipantUser.objects.create_participant(
            email="autosave@example.com",
            client_file=self.client_file,
            display_name="Auto S",
            password="testpass123",
        )
        self.assignment = SurveyAssignment.objects.create(
            survey=self.survey,
            participant_user=self.participant,
            client_file=self.client_file,
            status="in_progress",
        )
        # Second participant for IDOR tests
        self.client_file_b = ClientFile.objects.create(
            record_id="AUTO-002", status="active",
        )
        self.client_file_b.first_name = "Other"
        self.client_file_b.last_name = "Person"
        self.client_file_b.save()
        self.participant_b = ParticipantUser.objects.create_participant(
            email="other@example.com",
            client_file=self.client_file_b,
            display_name="Other P",
            password="testpass123",
        )
        self.assignment_b = SurveyAssignment.objects.create(
            survey=self.survey,
            participant_user=self.participant_b,
            client_file=self.client_file_b,
            status="in_progress",
        )

    def _portal_session(self, participant=None):
        """Set up a portal session for the participant."""
        p = participant or self.participant
        session = self.client.session
        session["_portal_participant_id"] = str(p.pk)
        session.save()

    def test_autosave_creates_partial_answer(self):
        self._portal_session()
        resp = self.client.post(
            f"/my/surveys/{self.assignment.pk}/save/",
            {"question_id": self.q1.pk, "value": "Alice"},
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(PartialAnswer.objects.count(), 1)
        pa = PartialAnswer.objects.first()
        self.assertEqual(pa.question, self.q1)
        # Verify the decrypted value matches what was saved
        from konote.encryption import decrypt_field
        self.assertEqual(decrypt_field(pa.value_encrypted), "Alice")

    def test_autosave_updates_existing_partial(self):
        self._portal_session()
        self.client.post(
            f"/my/surveys/{self.assignment.pk}/save/",
            {"question_id": self.q1.pk, "value": "Alice"},
            HTTP_HX_REQUEST="true",
        )
        self.client.post(
            f"/my/surveys/{self.assignment.pk}/save/",
            {"question_id": self.q1.pk, "value": "Bob"},
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(PartialAnswer.objects.count(), 1)
        # Verify value was actually updated, not just count
        from konote.encryption import decrypt_field
        pa = PartialAnswer.objects.first()
        self.assertEqual(decrypt_field(pa.value_encrypted), "Bob")

    def test_autosave_requires_htmx(self):
        self._portal_session()
        resp = self.client.post(
            f"/my/surveys/{self.assignment.pk}/save/",
            {"question_id": self.q1.pk, "value": "Alice"},
        )
        self.assertEqual(resp.status_code, 400)

    def test_form_loads_partial_answers(self):
        """When opening a form with partial answers, values are pre-filled."""
        from konote.encryption import encrypt_field
        PartialAnswer.objects.create(
            assignment=self.assignment,
            question=self.q1,
            value_encrypted=encrypt_field("Alice"),
        )
        self._portal_session()
        resp = self.client.get(
            f"/my/surveys/{self.assignment.pk}/fill/",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertIn("Alice", resp.content.decode())

    def test_submit_cleans_up_partial_answers(self):
        """After submit, partial answers are deleted."""
        from konote.encryption import encrypt_field
        PartialAnswer.objects.create(
            assignment=self.assignment,
            question=self.q1,
            value_encrypted=encrypt_field("dummy"),
        )
        self._portal_session()
        self.client.post(
            f"/my/surveys/{self.assignment.pk}/fill/",
            {f"q_{self.q1.pk}": "Final Answer", f"q_{self.q2.pk}": "3"},
        )
        self.assertEqual(PartialAnswer.objects.count(), 0)

    def test_autosave_idor_other_participants_assignment(self):
        """Participant A cannot auto-save to participant B's assignment."""
        self._portal_session(self.participant)
        resp = self.client.post(
            f"/my/surveys/{self.assignment_b.pk}/save/",
            {"question_id": self.q1.pk, "value": "Hacked"},
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(resp.status_code, 404)
        self.assertEqual(PartialAnswer.objects.count(), 0)

    def test_fill_idor_other_participants_assignment(self):
        """Participant A cannot access participant B's survey form."""
        self._portal_session(self.participant)
        resp = self.client.get(f"/my/surveys/{self.assignment_b.pk}/fill/")
        self.assertEqual(resp.status_code, 404)


@override_settings(FIELD_ENCRYPTION_KEY=TEST_KEY)
class SurveyLinkModelTests(TestCase):
    """Test SurveyLink model for shareable URLs."""

    databases = {"default", "audit"}

    def setUp(self):
        enc_module._fernet = None
        self.staff = User.objects.create_user(
            username="link_staff", password="testpass123",
            display_name="Link Staff",
        )
        self.survey = Survey.objects.create(
            name="Link Survey", status="active", created_by=self.staff,
        )
        SurveySection.objects.create(
            survey=self.survey, title="S1", sort_order=1,
        )

    def test_create_link(self):
        from apps.surveys.models import SurveyLink
        link = SurveyLink.objects.create(
            survey=self.survey,
            created_by=self.staff,
        )
        self.assertTrue(len(link.token) >= 32)
        self.assertTrue(link.is_active)

    def test_link_token_unique(self):
        from apps.surveys.models import SurveyLink
        link1 = SurveyLink.objects.create(
            survey=self.survey, created_by=self.staff,
        )
        link2 = SurveyLink.objects.create(
            survey=self.survey, created_by=self.staff,
        )
        self.assertNotEqual(link1.token, link2.token)

    def test_link_with_expiry(self):
        from apps.surveys.models import SurveyLink
        link = SurveyLink.objects.create(
            survey=self.survey,
            created_by=self.staff,
            expires_at=timezone.now() + timedelta(days=7),
        )
        self.assertFalse(link.is_expired)

    def test_expired_link(self):
        from apps.surveys.models import SurveyLink
        link = SurveyLink.objects.create(
            survey=self.survey,
            created_by=self.staff,
            expires_at=timezone.now() - timedelta(hours=1),
        )
        self.assertTrue(link.is_expired)


@override_settings(FIELD_ENCRYPTION_KEY=TEST_KEY)
class PublicSurveyViewTests(TestCase):
    """Test public survey form accessible via shareable link."""

    databases = {"default", "audit"}

    def setUp(self):
        enc_module._fernet = None
        self.staff = User.objects.create_user(
            username="pub_staff", password="testpass123",
            display_name="Public Staff",
        )
        self.survey = Survey.objects.create(
            name="Public Survey", status="active", created_by=self.staff,
        )
        self.section = SurveySection.objects.create(
            survey=self.survey, title="Feedback", sort_order=1,
        )
        self.q1 = SurveyQuestion.objects.create(
            section=self.section, question_text="How was your experience?",
            question_type="short_text", sort_order=1, required=True,
        )
        self.q2 = SurveyQuestion.objects.create(
            section=self.section,
            question_text="Rate accessibility",
            question_type="rating_scale",
            sort_order=2,
            required=True,
            min_value=1,
            max_value=5,
            options_json=[
                {"value": "1", "label": "Poor", "label_fr": "Faible"},
                {"value": "5", "label": "Excellent", "label_fr": "Excellent"},
            ],
        )
        self.link = SurveyLink.objects.create(
            survey=self.survey, created_by=self.staff,
        )

    def test_public_form_renders(self):
        resp = self.client.get(f"/s/{self.link.token}/")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Public Survey")

    def test_public_rating_scale_uses_fieldset_and_legend(self):
        resp = self.client.get(f"/s/{self.link.token}/")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, '<fieldset class="survey-question-group">', html=False)
        self.assertContains(resp, "<legend>")
        self.assertContains(resp, "Rate accessibility")

    def test_public_form_submit_creates_response(self):
        resp = self.client.post(
            f"/s/{self.link.token}/",
            {f"q_{self.q1.pk}": "Great!", f"q_{self.q2.pk}": "4"},
        )
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(SurveyResponse.objects.filter(channel="link").count(), 1)

    def test_expired_link_returns_gone(self):
        expired = SurveyLink.objects.create(
            survey=self.survey, created_by=self.staff,
            expires_at=timezone.now() - timedelta(hours=1),
        )
        resp = self.client.get(f"/s/{expired.token}/")
        self.assertEqual(resp.status_code, 410)

    def test_inactive_link_returns_gone(self):
        self.link.is_active = False
        self.link.save()
        resp = self.client.get(f"/s/{self.link.token}/")
        self.assertEqual(resp.status_code, 410)

    def test_invalid_token_returns_404(self):
        resp = self.client.get("/s/nonexistent-token/")
        self.assertEqual(resp.status_code, 404)

    def test_closed_survey_returns_gone(self):
        self.survey.status = "closed"
        self.survey.save()
        resp = self.client.get(f"/s/{self.link.token}/")
        self.assertEqual(resp.status_code, 410)


@override_settings(FIELD_ENCRYPTION_KEY=TEST_KEY)
class StaffLinkGenerationTests(TestCase):
    """Test staff UI for generating shareable survey links."""

    databases = {"default", "audit"}

    def setUp(self):
        enc_module._fernet = None
        self.staff = User.objects.create_user(
            username="linkgen_staff", password="testpass123",
            display_name="LinkGen Staff", is_admin=True,
        )
        self.client.login(username="linkgen_staff", password="testpass123")
        from django.core.cache import cache
        cache.delete("feature_toggles")
        FeatureToggle.objects.update_or_create(
            feature_key="surveys",
            defaults={"is_enabled": True},
        )
        self.survey = Survey.objects.create(
            name="LinkGen Survey", status="active", created_by=self.staff,
        )
        SurveySection.objects.create(
            survey=self.survey, title="S1", sort_order=1,
        )

    def test_generate_link_page_renders(self):
        resp = self.client.get(
            f"/manage/surveys/{self.survey.pk}/links/",
        )
        self.assertEqual(resp.status_code, 200)

    def test_create_link(self):
        from apps.surveys.models import SurveyLink
        resp = self.client.post(
            f"/manage/surveys/{self.survey.pk}/links/",
            {"action": "create"},
        )
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(SurveyLink.objects.filter(survey=self.survey).count(), 1)

    def test_deactivate_link(self):
        from apps.surveys.models import SurveyLink
        link = SurveyLink.objects.create(
            survey=self.survey, created_by=self.staff,
        )
        resp = self.client.post(
            f"/manage/surveys/{self.survey.pk}/links/",
            {"action": "deactivate", "link_id": link.pk},
        )
        link.refresh_from_db()
        self.assertFalse(link.is_active)


@override_settings(FIELD_ENCRYPTION_KEY=TEST_KEY)
class SurveyStaffPermissionTests(TestCase):
    """Test that staff survey views require login and correct permissions."""

    databases = {"default", "audit"}

    def setUp(self):
        enc_module._fernet = None
        from django.core.cache import cache
        cache.delete("feature_toggles")
        FeatureToggle.objects.update_or_create(
            feature_key="surveys",
            defaults={"is_enabled": True},
        )
        self.admin = User.objects.create_user(
            username="perm_admin", password="testpass123",
            display_name="Perm Admin", is_admin=True,
        )
        self.survey = Survey.objects.create(
            name="Perm Survey", status="active", created_by=self.admin,
        )
        SurveySection.objects.create(
            survey=self.survey, title="S1", sort_order=1,
        )

    def test_survey_links_requires_login(self):
        resp = self.client.get(f"/manage/surveys/{self.survey.pk}/links/")
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/auth/login/", resp.url)


@override_settings(FIELD_ENCRYPTION_KEY=TEST_KEY)
class PublicSurveySubmissionTests(TestCase):
    """Test public survey form submission creates correct data."""

    databases = {"default", "audit"}

    def setUp(self):
        enc_module._fernet = None
        self.staff = User.objects.create_user(
            username="pubsub_staff", password="testpass123",
            display_name="PubSub Staff",
        )
        self.survey = Survey.objects.create(
            name="PubSub Survey", status="active", created_by=self.staff,
        )
        self.section = SurveySection.objects.create(
            survey=self.survey, title="Feedback", sort_order=1,
        )
        self.q1 = SurveyQuestion.objects.create(
            section=self.section, question_text="How was it?",
            question_type="short_text", sort_order=1, required=True,
        )
        self.q_optional = SurveyQuestion.objects.create(
            section=self.section, question_text="Any comments?",
            question_type="short_text", sort_order=2, required=False,
        )
        self.link = SurveyLink.objects.create(
            survey=self.survey, created_by=self.staff,
        )

    def test_submit_creates_response_with_correct_values(self):
        """Verify the response and answer values are stored correctly."""
        resp = self.client.post(
            f"/s/{self.link.token}/",
            {f"q_{self.q1.pk}": "Excellent!"},
        )
        self.assertEqual(resp.status_code, 302)
        response = SurveyResponse.objects.get(channel="link")
        self.assertEqual(response.token, self.link.token)
        answer = response.answers.first()
        self.assertEqual(answer.value, "Excellent!")

    def test_identified_link_encrypts_respondent_name(self):
        self.link.collect_name = True
        self.link.save(update_fields=["collect_name"])

        resp = self.client.post(
            f"/s/{self.link.token}/",
            {
                "respondent_name": "Casey",
                f"q_{self.q1.pk}": "Excellent!",
            },
        )

        self.assertEqual(resp.status_code, 302)
        response = SurveyResponse.objects.get(channel="link")
        self.assertEqual(response.respondent_name_display, "Casey")
        self.assertNotEqual(response._respondent_name_encrypted, b"Casey")

    def test_anonymous_link_ignores_posted_respondent_name(self):
        self.survey.is_anonymous = True
        self.survey.save(update_fields=["is_anonymous"])
        self.link.collect_name = True
        self.link.save()

        resp = self.client.post(
            f"/s/{self.link.token}/",
            {
                "respondent_name": "Hidden Name",
                f"q_{self.q1.pk}": "Excellent!",
            },
        )

        self.assertEqual(resp.status_code, 302)
        response = SurveyResponse.objects.get(channel="link")
        self.assertEqual(response.respondent_name_display, "")

    def test_public_form_repopulates_on_error(self):
        """Previously entered values are preserved when validation fails."""
        resp = self.client.post(f"/s/{self.link.token}/", {
            f"q_{self.q_optional.pk}": "Keep this value",
            # Missing required field q1
        })
        self.assertEqual(resp.status_code, 200)  # Re-renders, not redirect
        self.assertContains(resp, "Keep this value")

    def test_honeypot_blocks_bots(self):
        """Submissions with honeypot field filled are silently discarded."""
        resp = self.client.post(
            f"/s/{self.link.token}/",
            {f"q_{self.q1.pk}": "spam", "website": "http://spam.com"},
        )
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(SurveyResponse.objects.count(), 0)


@override_settings(FIELD_ENCRYPTION_KEY=TEST_KEY)
class PublicSurveyBilingualTests(TestCase):
    """Test bilingual filter renders FR content when language is French."""

    databases = {"default", "audit"}

    def setUp(self):
        enc_module._fernet = None
        self.staff = User.objects.create_user(
            username="biling_staff", password="testpass123",
            display_name="Bilingual Staff",
        )
        self.survey = Survey.objects.create(
            name="English Name", name_fr="Nom français",
            description="English desc", description_fr="Description française",
            status="active", created_by=self.staff,
        )
        self.section = SurveySection.objects.create(
            survey=self.survey, title="Section EN", title_fr="Section FR",
            sort_order=1,
        )
        self.q = SurveyQuestion.objects.create(
            section=self.section, question_text="Q EN",
            question_text_fr="Q FR",
            question_type="short_text", sort_order=1,
        )
        self.link = SurveyLink.objects.create(
            survey=self.survey, created_by=self.staff,
        )

    def test_public_survey_bilingual_content(self):
        """When language is French, survey content renders in FR."""
        self.client.cookies.load({"django_language": "fr"})
        resp = self.client.get(f"/s/{self.link.token}/")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Nom français")
        self.assertContains(resp, "Description française")
        self.assertContains(resp, "Section FR")
        self.assertContains(resp, "Q FR")

    def test_required_error_uses_french_question_label(self):
        self.q.required = True
        self.q.save(update_fields=["required"])
        self.client.cookies.load({"django_language": "fr"})

        resp = self.client.post(f"/s/{self.link.token}/", {})

        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Q FR")
        self.assertNotContains(resp, "Q EN")

    def test_thank_you_uses_french_survey_name(self):
        self.client.cookies.load({"django_language": "fr"})

        resp = self.client.post(
            f"/s/{self.link.token}/",
            {f"q_{self.q.pk}": "Bonjour"},
            follow=True,
        )

        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Nom français")
        self.assertNotContains(resp, "English Name")


@override_settings(FIELD_ENCRYPTION_KEY=TEST_KEY)
class PublicSurveyAuditTests(TestCase):
    """Test audit trail for public survey submissions."""

    databases = {"default", "audit"}

    def setUp(self):
        enc_module._fernet = None
        self.staff = User.objects.create_user(
            username="audit_staff", password="testpass123",
            display_name="Audit Staff",
        )
        self.survey = Survey.objects.create(
            name="Audit Survey", status="active", created_by=self.staff,
        )
        self.section = SurveySection.objects.create(
            survey=self.survey, title="S1", sort_order=1,
        )
        self.q = SurveyQuestion.objects.create(
            section=self.section, question_text="Q1",
            question_type="short_text", sort_order=1, required=True,
        )
        self.link = SurveyLink.objects.create(
            survey=self.survey, created_by=self.staff,
        )

    def test_public_survey_audit_trail(self):
        from apps.audit.models import AuditLog
        self.client.post(f"/s/{self.link.token}/", {
            f"q_{self.q.pk}": "Test answer",
        })
        logs = AuditLog.objects.using("audit").filter(
            action="post", resource_type="survey",
        )
        self.assertEqual(logs.count(), 1)
        log = logs.first()
        self.assertEqual(log.metadata["survey_id"], self.survey.pk)
        self.assertEqual(log.metadata["channel"], "public_link")

    def test_exception_logging_redacts_full_token(self):
        with patch("apps.surveys.public_views.get_object_or_404", side_effect=Exception("boom")):
            with self.assertLogs("apps.surveys.public_views", level="ERROR") as captured:
                resp = self.client.get(f"/s/{self.link.token}/")

        self.assertEqual(resp.status_code, 200)
        joined = "\n".join(captured.output)
        self.assertNotIn(self.link.token, joined)
        self.assertIn(self.link.token[:8], joined)


@override_settings(FIELD_ENCRYPTION_KEY=TEST_KEY)
class PublicSurveySingleResponseTests(TestCase):
    """Test single_response cookie behaviour."""

    databases = {"default", "audit"}

    def setUp(self):
        enc_module._fernet = None
        self.staff = User.objects.create_user(
            username="single_staff", password="testpass123",
            display_name="Single Staff",
        )
        self.survey = Survey.objects.create(
            name="Single Survey", status="active", created_by=self.staff,
        )
        self.section = SurveySection.objects.create(
            survey=self.survey, title="S1", sort_order=1,
        )
        self.q = SurveyQuestion.objects.create(
            section=self.section, question_text="Q1",
            question_type="short_text", sort_order=1, required=True,
        )
        self.link = SurveyLink.objects.create(
            survey=self.survey, created_by=self.staff,
            single_response=True,
        )

    def test_single_response_sets_cookie(self):
        resp = self.client.post(f"/s/{self.link.token}/", {
            f"q_{self.q.pk}": "Answer",
        })
        self.assertEqual(resp.status_code, 302)
        cookie_key = f"survey_done_{self.link.token[:8]}"
        self.assertIn(cookie_key, resp.cookies)

    def test_single_response_blocks_second_attempt(self):
        # First submission
        self.client.post(f"/s/{self.link.token}/", {
            f"q_{self.q.pk}": "Answer",
        })
        # Second visit should show "already responded"
        resp = self.client.get(f"/s/{self.link.token}/")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Already Responded")


@override_settings(FIELD_ENCRYPTION_KEY=TEST_KEY, RATELIMIT_ENABLE=True)
class PublicSurveyRateLimitTests(TestCase):
    """Test GET throttling for public survey endpoints."""

    databases = {"default", "audit"}

    def setUp(self):
        enc_module._fernet = None
        cache.clear()
        self.staff = User.objects.create_user(
            username="rl_staff", password="testpass123",
            display_name="RateLimit Staff",
        )
        self.survey = Survey.objects.create(
            name="Rate Limited Survey", status="active", created_by=self.staff,
        )
        self.section = SurveySection.objects.create(
            survey=self.survey, title="S1", sort_order=1,
        )
        self.q = SurveyQuestion.objects.create(
            section=self.section, question_text="Q1",
            question_type="short_text", sort_order=1, required=True,
        )
        self.link = SurveyLink.objects.create(
            survey=self.survey, created_by=self.staff,
        )

    def tearDown(self):
        cache.clear()

    def test_public_form_get_rate_limited(self):
        url = f"/s/{self.link.token}/"
        for _ in range(120):
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 200)

        blocked = self.client.get(url)
        self.assertEqual(blocked.status_code, 429)
        self.assertEqual(blocked["Retry-After"], "300")


@override_settings(
    FIELD_ENCRYPTION_KEY=TEST_KEY,
    EMAIL_HASH_KEY="test-hash-key-staff",
)
class StaffSurveyAccessTests(TestCase):
    """Who can enter, read and dismiss a participant's surveys."""

    databases = {"default", "audit"}

    def setUp(self):
        enc_module._fernet = None
        self.staff = User.objects.create_user(
            username="sde_staff", password="testpass123",
            display_name="SDE Staff", is_admin=True,
        )
        self.client_obj = ClientFile.objects.create(
            record_id="SDE-001", status="active",
        )
        self.client_obj.first_name = "Test"
        self.client_obj.last_name = "Client"
        self.client_obj.save()
        # Ensure staff can access this client via program role
        self.program = Program.objects.create(name="SDE Program")
        ClientProgramEnrolment.objects.create(
            client_file=self.client_obj, program=self.program, status="active",
        )
        UserProgramRole.objects.create(
            user=self.staff, program=self.program, role=ROLE_STAFF, status="active",
        )

        self.survey = Survey.objects.create(
            name="Entry", created_by=self.staff, status="active",
        )
        self.s1 = SurveySection.objects.create(
            survey=self.survey, title="Main", sort_order=1,
        )
        self.q1 = SurveyQuestion.objects.create(
            section=self.s1, question_text="Has children?",
            question_type="yes_no", sort_order=1, required=True,
        )
        self.s2 = SurveySection.objects.create(
            survey=self.survey, title="Childcare", sort_order=2,
        )
        self.q2 = SurveyQuestion.objects.create(
            section=self.s2, question_text="Childcare needed?",
            question_type="yes_no", sort_order=1, required=True,
        )
        FeatureToggle.objects.update_or_create(
            feature_key="surveys", defaults={"is_enabled": True},
        )
        self.client.login(username="sde_staff", password="testpass123")

    def _entry_url(self):
        return f"/surveys/participant/{self.client_obj.pk}/enter/{self.survey.pk}/"

    def _sign_in(self, role, program=None):
        user = User.objects.create_user(username=f"access_{role}", password="testpass123", display_name=role)
        UserProgramRole.objects.create(user=user, program=program or self.program, role=role, status="active")
        self.client.force_login(user)

    def _response(self):
        response = SurveyResponse.objects.create(
            survey=self.survey, client_file=self.client_obj, channel="staff_entered",
        )
        answer = SurveyAnswer(response=response, question=self.q1)
        answer.value = "1"
        answer.save()
        return response

    def test_required_questions_in_every_section(self):
        resp = self.client.post(self._entry_url(), {f"q_{self.q1.pk}": "0"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(SurveyResponse.objects.count(), 0)
        resp = self.client.post(self._entry_url(), {f"q_{self.q1.pk}": "0", f"q_{self.q2.pk}": "1"})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(SurveyResponse.objects.get().answers.count(), 2)

    def test_form_starts_empty_and_keeps_answers_after_an_error(self):
        text = SurveyQuestion.objects.create(
            section=self.s1, question_text="Comments", question_type="long_text", sort_order=3,
        )
        self.assertNotContains(self.client.get(self._entry_url()), "{}")
        resp = self.client.post(self._entry_url(), {f"q_{self.q1.pk}": "1", f"q_{text.pk}": "Kept"})
        self.assertContains(resp, ">Kept</textarea>")
        self.assertContains(resp, '<option value="1" selected>')

    def test_rating_scale_without_typed_options_offers_min_to_max(self):
        SurveyQuestion.objects.create(
            section=self.s1, question_text="Rate us", question_type="rating_scale",
            sort_order=4, min_value=1, max_value=3,
        )
        resp = self.client.get(self._entry_url())
        self.assertContains(resp, 'type="radio"', count=3)

    def test_front_desk_and_executive_cannot_open_surveys(self):
        response = self._response()
        base = f"/surveys/participant/{self.client_obj.pk}/"
        for role in ("receptionist", "executive"):
            self._sign_in(role)
            for url in (base, f"{base}response/{response.pk}/", f"{base}assign/", self._entry_url()):
                with self.subTest(role=role, url=url):
                    self.assertIn(self.client.get(url).status_code, (302, 403))

    def test_only_the_participants_staff_can_dismiss_an_assignment(self):
        from apps.portal.models import ParticipantUser

        participant = ParticipantUser.objects.create_participant(
            email="sde@example.com", client_file=self.client_obj,
            display_name="T", password="testpass123",
        )
        assignment = SurveyAssignment.objects.create(
            survey=self.survey, participant_user=participant, client_file=self.client_obj,
        )
        url = f"/surveys/assignment/{assignment.pk}/dismiss/"
        self._sign_in("staff", Program.objects.create(name="Other program"))
        self.assertEqual(self.client.post(url).status_code, 403)
        assignment.refresh_from_db()
        self.assertEqual(assignment.status, "pending")
        self.client.login(username="sde_staff", password="testpass123")
        self.assertEqual(self.client.post(url).status_code, 302)
        assignment.refresh_from_db()
        self.assertEqual(assignment.status, "dismissed")

    def test_response_page_shows_answers_in_words(self):
        response = self._response()
        choice = SurveyQuestion.objects.create(
            section=self.s1, question_text="Which days?", question_type="multiple_choice",
            sort_order=2, options_json=[
                {"value": "1", "label": "Monday"}, {"value": "2", "label": "Tuesday", "label_fr": "Mardi"},
            ],
        )
        answer = SurveyAnswer(response=response, question=choice)
        answer.value = "1;2"
        answer.save()
        resp = self.client.get(f"/surveys/participant/{self.client_obj.pk}/response/{response.pk}/")
        self.assertContains(resp, "Monday, Tuesday")
        self.assertContains(resp, "Yes")


@override_settings(FIELD_ENCRYPTION_KEY=TEST_KEY)
class PublicSurveyConsentTests(TestCase):
    """Test the survey consent gate for public shareable links."""

    databases = {"default", "audit"}

    def setUp(self):
        enc_module._fernet = None
        self.staff = User.objects.create_user(
            username="consent_staff", password="testpass123",
            display_name="Consent Staff",
        )
        # Survey WITH consent text
        self.survey_with_consent = Survey.objects.create(
            name="Consent Survey",
            status="active",
            created_by=self.staff,
            consent_text="By continuing, you agree to participate in this survey.",
            consent_text_fr="En continuant, vous acceptez de participer.",
        )
        self.section = SurveySection.objects.create(
            survey=self.survey_with_consent, title="Feedback", sort_order=1,
        )
        self.q1 = SurveyQuestion.objects.create(
            section=self.section, question_text="How was it?",
            question_type="short_text", sort_order=1, required=True,
        )
        self.link_with_consent = SurveyLink.objects.create(
            survey=self.survey_with_consent, created_by=self.staff,
        )

        # Survey WITHOUT consent text
        self.survey_no_consent = Survey.objects.create(
            name="No Consent Survey",
            status="active",
            created_by=self.staff,
        )
        self.section_nc = SurveySection.objects.create(
            survey=self.survey_no_consent, title="Info", sort_order=1,
        )
        self.q_nc = SurveyQuestion.objects.create(
            section=self.section_nc, question_text="Your name?",
            question_type="short_text", sort_order=1,
        )
        self.link_no_consent = SurveyLink.objects.create(
            survey=self.survey_no_consent, created_by=self.staff,
        )

    def test_consent_required_shows_consent_page(self):
        """Survey with consent_text shows consent page on GET."""
        resp = self.client.get(f"/s/{self.link_with_consent.token}/")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "agree to participate")
        self.assertContains(resp, "consent_agree")
        # Should NOT show the survey questions
        self.assertNotContains(resp, "How was it?")

    def test_no_consent_goes_directly_to_form(self):
        """Survey without consent_text goes directly to the survey form."""
        resp = self.client.get(f"/s/{self.link_no_consent.token}/")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Your name?")
        self.assertNotContains(resp, "consent_agree")

    def test_consent_agreement_redirects_to_form(self):
        """Agreeing to consent stores session key and redirects to form."""
        url = f"/s/{self.link_with_consent.token}/"
        resp = self.client.post(url, {"consent_agree": "1"})
        self.assertEqual(resp.status_code, 302)
        self.assertIn(self.link_with_consent.token, resp.url)

        # Follow redirect — should now see the survey form
        resp2 = self.client.get(url)
        self.assertEqual(resp2.status_code, 200)
        self.assertContains(resp2, "How was it?")

    def test_consent_given_at_recorded_on_response(self):
        """consent_given_at is set on SurveyResponse when consent was required."""
        url = f"/s/{self.link_with_consent.token}/"
        # Step 1: give consent
        self.client.post(url, {"consent_agree": "1"})
        # Step 2: submit survey
        self.client.post(url, {f"q_{self.q1.pk}": "Great!"})

        response = SurveyResponse.objects.filter(
            survey=self.survey_with_consent,
        ).first()
        self.assertIsNotNone(response)
        self.assertIsNotNone(response.consent_given_at)

    def test_no_consent_response_has_null_consent_given_at(self):
        """consent_given_at is null when survey has no consent text."""
        url = f"/s/{self.link_no_consent.token}/"
        self.client.post(url, {f"q_{self.q_nc.pk}": "Alice"})

        response = SurveyResponse.objects.filter(
            survey=self.survey_no_consent,
        ).first()
        self.assertIsNotNone(response)
        self.assertIsNone(response.consent_given_at)

    def test_consent_required_without_session_redirects_to_consent(self):
        """Attempting to submit the form without consent session redirects back."""
        url = f"/s/{self.link_with_consent.token}/"
        # Try to submit without giving consent first
        resp = self.client.post(url, {f"q_{self.q1.pk}": "sneaky"})
        # Should show the consent page, not process the survey
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "consent_agree")
        self.assertEqual(SurveyResponse.objects.count(), 0)
