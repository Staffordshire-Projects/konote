"""Tests for AI HTMX endpoints — form validation, permission checks, mocked AI calls."""
from datetime import timedelta
from unittest.mock import patch

from cryptography.fernet import Fernet
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, Client, override_settings
from django.utils import timezone

from apps.admin_settings.models import FeatureToggle
from apps.auth_app.models import User
from apps.clients.models import ClientAccessBlock, ClientFile, ClientProgramEnrolment
from apps.notes.models import ProgressNote
from apps.plans.models import MetricDefinition, PlanSection
from apps.programs.models import Program, UserProgramRole
import konote.encryption as enc_module
from apps.auth_app.constants import ROLE_PROGRAM_MANAGER, ROLE_STAFF


TEST_KEY = Fernet.generate_key().decode()


@override_settings(
    FIELD_ENCRYPTION_KEY=TEST_KEY,
    OPENROUTER_API_KEY="test-key-123",
    INSIGHTS_API_BASE="https://ai.example.org/v1",
    INSIGHTS_ALLOWED_HOSTS=[],
    RATELIMIT_ENABLE=True,
)
class AIEndpointBaseTest(TestCase):
    """Base class with shared setUp for AI endpoint tests."""

    databases = {"default", "audit"}

    def setUp(self):
        enc_module._fernet = None
        cache.clear()
        self.http = Client()

        self.user = User.objects.create_user(
            username="staff", password="pass", display_name="Staff"
        )
        self.program = Program.objects.create(name="Housing")
        UserProgramRole.objects.create(
            user=self.user, program=self.program, role=ROLE_STAFF, status="active"
        )

        # Enable the AI feature toggle
        FeatureToggle.objects.create(feature_key="ai_assist_tools_only", is_enabled=True)

    def tearDown(self):
        cache.clear()
        enc_module._fernet = None


class SuggestTargetViewTest(AIEndpointBaseTest):
    """Test the suggest-target AI endpoint."""

    def setUp(self):
        super().setUp()
        self.url = "/ai/suggest-target/"
        # Suggest-target sends the participant's own words, so it needs the
        # participant data switch as well.
        FeatureToggle.objects.update_or_create(
            feature_key="ai_assist_participant_data", defaults={"is_enabled": True},
        )

        self.client_file = ClientFile()
        self.client_file.first_name = "Jayden"
        self.client_file.last_name = "Martinez"
        self.client_file.save()
        ClientProgramEnrolment.objects.create(
            client_file=self.client_file, program=self.program, status="active"
        )

        self.section = PlanSection.objects.create(
            client_file=self.client_file, name="Social Goals", program=self.program,
        )
        self.metric = MetricDefinition.objects.create(
            name="Progress", definition="1-5 progress scale", category="general",
            min_value=1, max_value=5, unit="score",
        )

    def test_unauthenticated_redirected(self):
        resp = self.http.post(self.url, {
            "participant_words": "I want to make a friend",
            "client_id": self.client_file.pk,
        })
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/auth/login", resp.url)

    def test_missing_words_returns_error(self):
        self.http.login(username="staff", password="pass")
        resp = self.http.post(self.url, {"client_id": self.client_file.pk})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "describe what the participant")

    def test_missing_client_id_returns_error(self):
        self.http.login(username="staff", password="pass")
        resp = self.http.post(self.url, {"participant_words": "I want a friend"})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "describe what the participant")

    def test_ai_disabled_returns_403(self):
        FeatureToggle.objects.filter(feature_key="ai_assist_tools_only").update(is_enabled=False)
        self.http.login(username="staff", password="pass")
        resp = self.http.post(self.url, {
            "participant_words": "I want a friend",
            "client_id": self.client_file.pk,
        })
        self.assertEqual(resp.status_code, 403)

    def test_participant_data_switch_off_returns_403(self):
        FeatureToggle.objects.filter(feature_key="ai_assist_participant_data").delete()
        self.http.login(username="staff", password="pass")
        with patch("konote.ai.requests.post") as mock_post:
            resp = self.http.post(self.url, {
                "participant_words": "I want a friend",
                "client_id": self.client_file.pk,
            })
        self.assertEqual(resp.status_code, 403)
        mock_post.assert_not_called()

    @override_settings(INSIGHTS_API_BASE="")
    def test_no_participant_service_returns_403(self):
        self.http.login(username="staff", password="pass")
        resp = self.http.post(self.url, {
            "participant_words": "I want a friend",
            "client_id": self.client_file.pk,
        })
        self.assertEqual(resp.status_code, 403)

    def test_invalid_client_id_returns_404(self):
        self.http.login(username="staff", password="pass")
        resp = self.http.post(self.url, {
            "participant_words": "I want a friend",
            "client_id": 99999,
        })
        self.assertEqual(resp.status_code, 404)

    @patch("konote.ai.suggest_target")
    def test_happy_path_returns_suggestion_card(self, mock_suggest):
        mock_suggest.return_value = {
            "name": "Build social connections",
            "description": "Jayden will identify and reach out to one person outside the group for a social activity within 3 months.",
            "client_goal": "I want to make a friend that I can go out with",
            "suggested_section": "Social Goals",
            "metrics": [
                {"metric_id": self.metric.pk, "name": "Progress", "reason": "Tracks steps toward goal"},
            ],
        }
        self.http.login(username="staff", password="pass")
        resp = self.http.post(self.url, {
            "participant_words": "I want to make a friend that I can go out with",
            "client_id": self.client_file.pk,
        })
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Build social connections")
        self.assertContains(resp, "btn-use-suggestion")
        self.assertContains(resp, "btn-edit-suggestion")
        self.assertContains(resp, "btn-start-over")
        mock_suggest.assert_called_once()

    @patch("konote.ai.suggest_target")
    def test_ai_failure_returns_error_partial(self, mock_suggest):
        mock_suggest.return_value = None
        self.http.login(username="staff", password="pass")
        resp = self.http.post(self.url, {
            "participant_words": "I want a friend",
            "client_id": self.client_file.pk,
        })
        self.assertEqual(resp.status_code, 200)
        self.assertContains(
            resp,
            "AI suggestion couldn't be generated right now. You can add the target manually.",
        )
        self.assertContains(resp, "btn-show-manual-form")

    @patch("konote.ai.suggest_target")
    def test_section_pk_resolved_for_matching_section(self, mock_suggest):
        mock_suggest.return_value = {
            "name": "Build social connections",
            "description": "SMART description",
            "client_goal": "Make a friend",
            "suggested_section": "Social Goals",
            "metrics": [],
        }
        self.http.login(username="staff", password="pass")
        resp = self.http.post(self.url, {
            "participant_words": "Make a friend",
            "client_id": self.client_file.pk,
        })
        self.assertEqual(resp.status_code, 200)
        # The matched_section_pk should be set in the template context
        self.assertContains(resp, str(self.section.pk))

    @patch("konote.ai.suggest_target")
    def test_pii_scrubbed_before_ai_call(self, mock_suggest):
        """Participant's name should be scrubbed from the words sent to AI."""
        mock_suggest.return_value = {
            "name": "Build social connections",
            "description": "SMART description",
            "client_goal": "Make a friend",
            "suggested_section": "Social Goals",
            "metrics": [],
        }
        self.http.login(username="staff", password="pass")
        resp = self.http.post(self.url, {
            "participant_words": "Jayden wants to make a friend",
            "client_id": self.client_file.pk,
        })
        self.assertEqual(resp.status_code, 200)
        # The AI function should have been called with scrubbed text
        call_args = mock_suggest.call_args[0]
        scrubbed_words = call_args[0]
        self.assertNotIn("Jayden", scrubbed_words)

    @patch("konote.ai.suggest_target")
    def test_names_in_goal_areas_and_scales_are_removed(self, mock_suggest):
        """Goal areas and scales can be written for one person."""
        PlanSection.objects.create(
            client_file=self.client_file, name="Jayden at school", program=self.program,
        )
        MetricDefinition.objects.create(
            name="Jayden's week", definition="How Martinez rates the week",
            category="custom", owning_program=self.program,
        )
        mock_suggest.return_value = {
            "name": "Goal", "description": "D", "client_goal": "G",
            "suggested_section": "[NAME] at school", "metrics": [],
        }
        self.http.login(username="staff", password="pass")
        resp = self.http.post(self.url, {
            "participant_words": "I want to pass", "client_id": self.client_file.pk,
        })
        sent = str(mock_suggest.call_args)
        self.assertNotIn("Jayden", sent)
        self.assertNotIn("Martinez", sent)
        # The worker still sees the real goal area
        self.assertContains(resp, "Jayden at school")

    @patch("konote.ai.suggest_target")
    def test_draft_is_encrypted_in_the_session_and_tied_to_the_participant(self, mock_suggest):
        mock_suggest.return_value = {
            "name": "Make a friend", "description": "D", "client_goal": "G",
            "suggested_section": "Social Goals", "metrics": [],
        }
        self.http.login(username="staff", password="pass")
        self.http.post(self.url, {
            "participant_words": "I feel alone", "client_id": self.client_file.pk,
        })
        stored = {
            k: v for k, v in self.http.session.items() if k.startswith("goal_suggestion_")
        }
        self.assertEqual(len(stored), 1)
        key, value = stored.popitem()
        self.assertTrue(key.startswith(f"goal_suggestion_{self.client_file.pk}_"))
        self.assertNotIn("alone", value)

        other = ClientFile.objects.create()
        ClientProgramEnrolment.objects.create(
            client_file=other, program=self.program, status="active",
        )
        resp = self.http.post(f"/plans/participant/{other.pk}/goals/save-suggestion/", {"suggestion_key": key})
        self.assertContains(resp, "expired")

    @patch("konote.ai.suggest_target", return_value=None)
    def test_use_is_recorded_without_the_words(self, _mock_suggest):
        from apps.audit.models import AuditLog

        self.http.login(username="staff", password="pass")
        self.http.post(self.url, {
            "participant_words": "I feel alone", "client_id": self.client_file.pk,
        })
        log = AuditLog.objects.using("audit").get(resource_type="ai_request")
        self.assertEqual(log.resource_id, self.client_file.pk)
        self.assertEqual(log.metadata["sent_to"], "ai.example.org")
        self.assertNotIn("alone", str(log.metadata))

    @patch("konote.ai.suggest_target")
    def test_blocked_worker_is_refused(self, mock_suggest):
        ClientAccessBlock.objects.create(
            user=self.user, client_file=self.client_file, reason="conflict",
        )
        self.http.login(username="staff", password="pass")
        resp = self.http.post(self.url, {
            "participant_words": "I feel alone", "client_id": self.client_file.pk,
        })
        self.assertEqual(resp.status_code, 403)
        mock_suggest.assert_not_called()


class OutcomeInsightsToggleTest(AIEndpointBaseTest):
    """Test that outcome_insights_view requires the participant data toggle."""

    def setUp(self):
        super().setUp()
        self.url = "/ai/outcome-insights/"
        UserProgramRole.objects.filter(user=self.user).update(role=ROLE_PROGRAM_MANAGER)

    def test_tools_only_without_participant_data_returns_403(self):
        """ai_assist_tools_only ON but ai_assist_participant_data OFF → 403."""
        # tools_only is already enabled from base setUp
        self.http.login(username="staff", password="pass")
        resp = self.http.post(self.url, {
            "program_id": self.program.pk,
            "date_from": "2026-01-01",
            "date_to": "2026-01-31",
        })
        self.assertEqual(resp.status_code, 403)

    def test_participant_data_enabled_allows_access(self):
        """Both toggles ON → endpoint proceeds (may return error for no data, not 403)."""
        FeatureToggle.objects.create(
            feature_key="ai_assist_participant_data", is_enabled=True,
        )
        self.http.login(username="staff", password="pass")
        resp = self.http.post(self.url, {
            "program_id": self.program.pk,
            "date_from": "2026-01-01",
            "date_to": "2026-01-31",
        })
        # Should NOT be 403 — it proceeds to the "not enough data" check
        self.assertNotEqual(resp.status_code, 403)

    def test_tools_off_blocks_participant_data(self):
        """If ai_assist_tools_only is OFF, participant data is also blocked (dependency)."""
        FeatureToggle.objects.filter(
            feature_key="ai_assist_tools_only"
        ).update(is_enabled=False)
        FeatureToggle.objects.create(
            feature_key="ai_assist_participant_data", is_enabled=True,
        )
        self.http.login(username="staff", password="pass")
        resp = self.http.post(self.url, {
            "program_id": self.program.pk,
            "date_from": "2026-01-01",
            "date_to": "2026-01-31",
        })
        self.assertEqual(resp.status_code, 403)

    def _add_quotes(self, count=16):
        """Notes from enough participants for quotes to be used."""
        FeatureToggle.objects.create(
            feature_key="ai_assist_participant_data", is_enabled=True,
        )
        clients = []
        for i in range(count):
            client = ClientFile()
            client.first_name = f"Zephyrine{i}"
            client.last_name = "Quillfeather"
            client.save()
            # Discharged: names must be removed for past participants too
            ClientProgramEnrolment.objects.create(
                client_file=client, program=self.program,
                status="active" if i else "finished",
            )
            ProgressNote.objects.create(
                client_file=client, author=self.user, author_program=self.program,
                participant_suggestion=f"Zephyrine0 and I want evening sessions, number {i}",
                suggestion_priority="important",
            )
            clients.append(client)
        return clients

    def _post(self):
        today = timezone.localdate()
        return self.http.post(self.url, {
            "program_id": self.program.pk,
            "date_from": (today - timedelta(days=30)).isoformat(),
            "date_to": today.isoformat(),
        })

    @patch("konote.ai.generate_outcome_insights", return_value=None)
    def test_names_of_past_participants_are_removed(self, mock_ai):
        self._add_quotes()
        self.http.login(username="staff", password="pass")
        self._post()
        mock_ai.assert_called_once()
        self.assertIn("evening sessions", str(mock_ai.call_args))
        self.assertNotIn("Zephyrine", str(mock_ai.call_args))

    @patch("konote.ai.generate_outcome_insights", return_value=None)
    def test_quotes_of_blocked_participants_are_not_sent(self, mock_ai):
        clients = self._add_quotes(count=18)
        ClientAccessBlock.objects.create(
            user=self.user, client_file=clients[3], reason="conflict",
        )
        self.http.login(username="staff", password="pass")
        self._post()
        texts = [q["text"] for q in mock_ai.call_args.args[3]]
        self.assertTrue(texts)
        self.assertFalse([t for t in texts if t.endswith("number 3")])

    def test_front_desk_is_refused(self):
        self._add_quotes(count=1)
        UserProgramRole.objects.filter(user=self.user).update(role="receptionist")
        self.http.login(username="staff", password="pass")
        self.assertEqual(self._post().status_code, 403)


class ValidateSuggestTargetResponseTest(SimpleTestCase):
    """Unit tests for _validate_suggest_target_response — no DB needed."""

    def test_metric_catalogue_uses_metric_id_key(self):
        """Regression for BUG-AI1: catalogue dicts use 'metric_id', not 'id'."""
        from konote.ai import _validate_suggest_target_response

        catalogue = [
            {"metric_id": 1, "name": "PHQ-9", "definition": "Depression scale", "category": "mental_health"},
            {"metric_id": 2, "name": "GAD-7", "definition": "Anxiety scale", "category": "mental_health"},
        ]
        response = {
            "name": "Improve wellbeing",
            "description": "SMART description here",
            "client_goal": "Feel better",
            "suggested_section": "Health",
            "metrics": [
                {"metric_id": 1, "name": "PHQ-9", "reason": "Tracks depression"},
                {"metric_id": 999, "name": "Invalid", "reason": "Not in catalogue"},
            ],
        }
        result = _validate_suggest_target_response(response, catalogue)
        self.assertIsNotNone(result)
        # Valid metric kept, invalid metric filtered out
        self.assertEqual(len(result["metrics"]), 1)
        self.assertEqual(result["metrics"][0]["metric_id"], 1)
