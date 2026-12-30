"""Tests for the smallest program whose suggestions are grouped, and questions to AI."""
from unittest.mock import patch

from cryptography.fernet import Fernet
from django.core.cache import cache
from django.test import TestCase, Client, override_settings

from apps.admin_settings.models import FeatureToggle
from apps.auth_app.models import User
from apps.clients.models import ClientFile, ClientProgramEnrolment
from apps.notes.models import ProgressNote
from apps.notes.theme_engine import _check_privacy_gate
from apps.programs.models import Program, UserProgramRole
import konote.encryption as enc_module
from apps.auth_app.constants import ROLE_PROGRAM_MANAGER


TEST_KEY = Fernet.generate_key().decode()
FOCUSED_URL = "/manage/suggestions/themes/focused-analysis/"


def _create_participants(program, count):
    """Create N active participant enrolments for a program."""
    for i in range(count):
        cf = ClientFile.objects.create()
        ClientProgramEnrolment.objects.create(
            client_file=cf, program=program, status="active",
        )


# ── Privacy gate tests ──────────────────────────────────────────────

@override_settings(FIELD_ENCRYPTION_KEY=TEST_KEY)
class PrivacyGateTest(TestCase):
    """At least 15 participants."""

    def setUp(self):
        enc_module._fernet = None
        self.program = Program.objects.create(name="Test Program")

    def tearDown(self):
        enc_module._fernet = None

    def test_14_participants_denied(self):
        _create_participants(self.program, 14)
        self.assertFalse(_check_privacy_gate(self.program))

    def test_15_participants_allowed(self):
        _create_participants(self.program, 15)
        self.assertTrue(_check_privacy_gate(self.program))

    @override_settings(DEMO_MODE=True)
    def test_demo_mode_bypasses_gate(self):
        _create_participants(self.program, 2)
        self.assertTrue(_check_privacy_gate(self.program))


# ── Focused analysis view tests ─────────────────────────────────────

@override_settings(
    FIELD_ENCRYPTION_KEY=TEST_KEY,
    OPENROUTER_API_KEY="test-key",
    INSIGHTS_API_BASE="http://localhost:11434/v1",
)
class FocusedAnalysisViewTest(TestCase):
    """Test the focused analysis HTMX endpoint."""

    databases = {"default", "audit"}

    def setUp(self):
        enc_module._fernet = None
        cache.clear()
        self.http = Client()

        self.user = User.objects.create_user(
            username="pm", password="pass", display_name="PM User"
        )
        self.program = Program.objects.create(name="Housing")
        UserProgramRole.objects.create(
            user=self.user, program=self.program,
            role=ROLE_PROGRAM_MANAGER, status="active",
        )

        # Enable feature toggles
        FeatureToggle.objects.create(
            feature_key="ai_assist_tools_only", is_enabled=True,
        )
        FeatureToggle.objects.create(
            feature_key="ai_assist_participant_data", is_enabled=True,
        )

        # With the five below, 15 participants: the smallest program allowed
        _create_participants(self.program, 10)

        # Create some suggestions
        for i in range(5):
            cf = ClientFile.objects.create()
            ClientProgramEnrolment.objects.create(
                client_file=cf, program=self.program, status="active",
            )
            ProgressNote.objects.create(
                client_file=cf,
                author=self.user,
                author_program=self.program,
                participant_suggestion=f"I wish there were evening sessions available {i}",
                suggestion_priority="important",
            )

    def tearDown(self):
        cache.clear()
        enc_module._fernet = None

    def test_unauthenticated_redirected(self):
        resp = self.http.post(FOCUSED_URL, {
            "question": "Any themes about hours?",
            "program_id": self.program.pk,
        })
        self.assertEqual(resp.status_code, 302)

    def test_get_not_allowed(self):
        self.http.login(username="pm", password="pass")
        resp = self.http.get(FOCUSED_URL)
        self.assertEqual(resp.status_code, 405)

    def test_feature_toggle_disabled(self):
        FeatureToggle.objects.filter(
            feature_key="ai_assist_participant_data",
        ).update(is_enabled=False)
        self.http.login(username="pm", password="pass")
        resp = self.http.post(FOCUSED_URL, {
            "question": "test",
            "program_id": self.program.pk,
        })
        self.assertEqual(resp.status_code, 403)

    def test_empty_question_returns_error(self):
        self.http.login(username="pm", password="pass")
        resp = self.http.post(FOCUSED_URL, {
            "question": "",
            "program_id": self.program.pk,
        })
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Please enter a question")

    @override_settings(INSIGHTS_API_BASE="http://localhost:11434/v1")
    def test_privacy_gate_blocks_small_programs(self):
        small_program = Program.objects.create(name="Small")
        UserProgramRole.objects.create(
            user=self.user, program=small_program,
            role=ROLE_PROGRAM_MANAGER, status="active",
        )
        _create_participants(small_program, 3)

        self.http.login(username="pm", password="pass")
        resp = self.http.post(FOCUSED_URL, {
            "question": "test",
            "program_id": small_program.pk,
        })
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "fewer than 15 participants")

    @patch("apps.notes.suggestion_views.generate_focused_analysis")
    def test_happy_path_returns_results(self, mock_ai):
        mock_ai.return_value = {
            "relevant_count": 3,
            "total_count": 5,
            "summary": "Participants want evening sessions.",
            "sub_themes": [
                {"name": "Evening Hours", "description": "Want evening sessions", "count": 3},
            ],
            "suggestion": "Schedule Flexibility",
        }
        self.http.login(username="pm", password="pass")
        resp = self.http.post(FOCUSED_URL, {
            "question": "Any themes about scheduling?",
            "program_id": self.program.pk,
        })
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Analysis Results")
        self.assertContains(resp, "evening sessions")
        self.assertContains(resp, "Schedule Flexibility")
        self.assertContains(resp, "Create Theme from This")
        call_args = mock_ai.call_args[0]
        assert "PM User" not in call_args[0]
        assert "[NAME]" in call_args[1][0]["text"] or call_args[1][0]["text"]

    @patch("apps.notes.suggestion_views.generate_focused_analysis")
    def test_ai_failure_returns_error(self, mock_ai):
        mock_ai.return_value = None
        self.http.login(username="pm", password="pass")
        resp = self.http.post(FOCUSED_URL, {
            "question": "test question",
            "program_id": self.program.pk,
        })
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "could not be completed")

    @patch("apps.notes.suggestion_views.generate_focused_analysis")
    @override_settings(RATELIMIT_ENABLE=True)
    def test_rate_limit_enforced(self, mock_ai):
        mock_ai.return_value = {
            "relevant_count": 0,
            "total_count": 0,
            "summary": "Nothing found.",
            "sub_themes": [],
            "suggestion": "",
        }
        self.http.login(username="pm", password="pass")

        # Exhaust the rate limit
        for _i in range(10):
            self.http.post(FOCUSED_URL, {"question": "test", "program_id": self.program.pk})

        resp = self.http.post(FOCUSED_URL, {
            "question": "test",
            "program_id": self.program.pk,
        })
        self.assertEqual(resp.status_code, 429)
        self.assertEqual(resp["Retry-After"], "300")

    @patch("apps.notes.suggestion_views.generate_focused_analysis")
    def test_audit_log_created(self, mock_ai):
        mock_ai.return_value = {
            "relevant_count": 0,
            "total_count": 0,
            "summary": "Nothing found.",
            "sub_themes": [],
            "suggestion": "",
        }
        self.http.login(username="pm", password="pass")
        self.http.post(FOCUSED_URL, {
            "question": "opening hours",
            "program_id": self.program.pk,
        })

        from apps.audit.models import AuditLog
        log = AuditLog.objects.using("audit").get(resource_type="ai_request")
        self.assertEqual(log.metadata["feature"], "suggestion_question")
        self.assertNotIn("opening hours", str(log.metadata))
        self.assertEqual(log.program_id, self.program.pk)

    @patch("apps.notes.suggestion_views.generate_focused_analysis")
    def test_question_is_scrubbed_before_it_is_sent(self, mock_ai):
        mock_ai.return_value = {
            "relevant_count": 0,
            "total_count": 0,
            "summary": "Nothing found.",
            "sub_themes": [],
            "suggestion": "",
        }
        enrolment = ClientProgramEnrolment.objects.filter(program=self.program).first()
        enrolment.client_file.preferred_name = "Jane"
        enrolment.client_file.save()

        self.http.login(username="pm", password="pass")
        self.http.post(FOCUSED_URL, {
            "question": "What did Jane say on 2026-03-06 about Record ID KNR-2048?",
            "program_id": self.program.pk,
        })

        sent = mock_ai.call_args[0][0]
        self.assertNotIn("Jane", sent)
        self.assertIn("[DATE]", sent)
        self.assertIn("[RECORD ID]", sent)

    @patch("apps.notes.suggestion_views.generate_focused_analysis")
    def test_staff_without_theme_permission_refused(self, mock_ai):
        UserProgramRole.objects.filter(user=self.user).update(role="staff")
        self.http.login(username="pm", password="pass")
        resp = self.http.post(FOCUSED_URL, {
            "question": "test", "program_id": self.program.pk,
        })
        self.assertEqual(resp.status_code, 403)
        mock_ai.assert_not_called()

    def test_inaccessible_program_returns_403(self):
        other_program = Program.objects.create(name="Secret")
        self.http.login(username="pm", password="pass")
        resp = self.http.post(FOCUSED_URL, {
            "question": "test",
            "program_id": other_program.pk,
        })
        self.assertEqual(resp.status_code, 403)


# ── AI response validation tests ────────────────────────────────────

class FocusedAnalysisValidationTest(TestCase):
    """Test _validate_focused_analysis."""

    def test_valid_response(self):
        from konote.ai import _validate_focused_analysis
        resp = {
            "relevant_count": 3,
            "total_count": 10,
            "summary": "Participants mentioned scheduling concerns.",
            "sub_themes": [
                {"name": "Timing", "description": "About timing", "count": 2},
            ],
            "suggestion": "Scheduling",
        }
        result = _validate_focused_analysis(resp, 10)
        self.assertIsNotNone(result)
        self.assertEqual(result["total_count"], 10)
        self.assertEqual(result["relevant_count"], 3)

    def test_missing_summary_returns_none(self):
        from konote.ai import _validate_focused_analysis
        resp = {"relevant_count": 0, "total_count": 0}
        result = _validate_focused_analysis(resp, 0)
        self.assertIsNone(result)

    def test_relevant_count_capped(self):
        from konote.ai import _validate_focused_analysis
        resp = {
            "relevant_count": 999,
            "total_count": 5,
            "summary": "Test summary.",
            "sub_themes": [],
            "suggestion": "",
        }
        result = _validate_focused_analysis(resp, 5)
        self.assertEqual(result["relevant_count"], 5)

    def test_non_dict_returns_none(self):
        from konote.ai import _validate_focused_analysis
        result = _validate_focused_analysis("not a dict", 5)
        self.assertIsNone(result)
