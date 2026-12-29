"""Tests for report export CSV generation and insights data.

Covers BUG-AI2: get_structured_insights() must return JSON-serializable
dicts (no gettext_lazy proxies as keys).

Covers CHART-TIME1: client_analysis timeframe filter.

Covers IMPROVE-4: get_quarter_range() and get_quarter_choices() utility functions.
"""
import json
from datetime import date, timedelta

from cryptography.fernet import Fernet
from django.test import Client as HttpClient, SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from apps.reports.utils import get_quarter_range, get_quarter_choices
from apps.auth_app.constants import ROLE_EXECUTIVE, ROLE_PROGRAM_MANAGER, ROLE_STAFF


TEST_KEY = Fernet.generate_key().decode()


@override_settings(FIELD_ENCRYPTION_KEY=TEST_KEY)
class StructuredInsightsJSONTest(TestCase):
    """Regression for BUG-AI2: get_structured_insights() must be JSON-serializable."""

    databases = {"default", "audit"}

    def setUp(self):
        import konote.encryption as enc_module
        enc_module._fernet = None

        from apps.auth_app.models import User
        from apps.clients.models import ClientFile, ClientProgramEnrolment
        from apps.notes.models import ProgressNote
        from apps.programs.models import Program, UserProgramRole

        self.user = User.objects.create_user(
            username="reporter", password="pass", display_name="Reporter"
        )
        self.program = Program.objects.create(name="Housing")
        UserProgramRole.objects.create(
            user=self.user, program=self.program, role=ROLE_STAFF, status="active"
        )
        self.client_file = ClientFile()
        self.client_file.first_name = "Test"
        self.client_file.last_name = "Client"
        self.client_file.save()
        ClientProgramEnrolment.objects.create(
            client_file=self.client_file, program=self.program, status="active"
        )
        # Create a note with an engagement observation to trigger label lookup
        ProgressNote.objects.create(
            client_file=self.client_file,
            author=self.user,
            engagement_observation="engaged",
        )

    def tearDown(self):
        import konote.encryption as enc_module
        enc_module._fernet = None

    def test_insights_dict_is_json_serializable(self):
        """All dict keys must be plain str, not gettext_lazy proxies."""
        from apps.reports.insights import get_structured_insights

        result = get_structured_insights(program=self.program)
        # This will raise TypeError if any keys are lazy proxies
        serialized = json.dumps(result)
        self.assertIsInstance(serialized, str)
        self.assertGreater(result["note_count"], 0)


@override_settings(FIELD_ENCRYPTION_KEY=TEST_KEY)
class AnalysisChartTimeframeTest(TestCase):
    """CHART-TIME1: Analysis chart timeframe filter tests."""

    databases = {"default", "audit"}

    def setUp(self):
        import konote.encryption as enc_module
        enc_module._fernet = None

        from apps.auth_app.models import User
        from apps.clients.models import ClientFile, ClientProgramEnrolment
        from apps.notes.models import MetricValue, ProgressNote, ProgressNoteTarget
        from apps.plans.models import MetricDefinition, PlanSection, PlanTarget, PlanTargetMetric
        from apps.programs.models import Program, UserProgramRole

        self.http = HttpClient()
        self.user = User.objects.create_user(
            username="analyst", password="pass", display_name="Analyst"
        )
        self.program = Program.objects.create(name="Coaching")
        UserProgramRole.objects.create(
            user=self.user, program=self.program, role=ROLE_STAFF, status="active"
        )
        self.client_file = ClientFile()
        self.client_file.first_name = "Chart"
        self.client_file.last_name = "Test"
        self.client_file.save()
        ClientProgramEnrolment.objects.create(
            client_file=self.client_file, program=self.program, status="active"
        )

        section = PlanSection.objects.create(
            client_file=self.client_file, name="Goals", program=self.program,
        )
        self.target = PlanTarget.objects.create(
            plan_section=section, client_file=self.client_file, name="Confidence",
        )
        self.metric = MetricDefinition.objects.create(
            name="Score", min_value=0, max_value=10, unit="pts",
            definition="Test metric", category="general",
        )
        PlanTargetMetric.objects.create(plan_target=self.target, metric_def=self.metric)

        # Create an old note (90 days ago) and a recent note (5 days ago).
        # Use backdate since created_at is auto_now_add and can't be overridden.
        old_note = ProgressNote.objects.create(
            client_file=self.client_file, author=self.user,
            backdate=timezone.now() - timedelta(days=90),
        )
        old_pnt = ProgressNoteTarget.objects.create(
            progress_note=old_note, plan_target=self.target,
        )
        MetricValue.objects.create(
            metric_def=self.metric, progress_note_target=old_pnt, value="3",
        )

        recent_note = ProgressNote.objects.create(
            client_file=self.client_file, author=self.user,
            backdate=timezone.now() - timedelta(days=5),
        )
        recent_pnt = ProgressNoteTarget.objects.create(
            progress_note=recent_note, plan_target=self.target,
        )
        MetricValue.objects.create(
            metric_def=self.metric, progress_note_target=recent_pnt, value="7",
        )

    def tearDown(self):
        import konote.encryption as enc_module
        enc_module._fernet = None

    def test_analysis_no_filter_returns_all_data(self):
        """Default (no filter) returns both old and recent data points."""
        self.http.login(username="analyst", password="pass")
        resp = self.http.get(
            f"/reports/participant/{self.client_file.pk}/analysis/"
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "chart-data")
        # Both data points should be in the chart data
        content = resp.content.decode()
        self.assertIn('"value": 3.0', content)
        self.assertIn('"value": 7.0', content)

    def test_analysis_30d_filter_excludes_old_data(self):
        """30-day filter only shows recent data, not old."""
        self.http.login(username="analyst", password="pass")
        resp = self.http.get(
            f"/reports/participant/{self.client_file.pk}/analysis/?timeframe=30d"
        )
        self.assertEqual(resp.status_code, 200)
        content = resp.content.decode()
        self.assertIn('"value": 7.0', content)
        self.assertNotIn('"value": 3.0', content)

    def test_analysis_all_time_returns_everything(self):
        """Explicit 'all' timeframe returns all data."""
        self.http.login(username="analyst", password="pass")
        resp = self.http.get(
            f"/reports/participant/{self.client_file.pk}/analysis/?timeframe=all"
        )
        self.assertEqual(resp.status_code, 200)
        content = resp.content.decode()
        self.assertIn('"value": 3.0', content)
        self.assertIn('"value": 7.0', content)

    def test_analysis_manual_date_range(self):
        """Manual date_from/date_to filters data by date range."""
        self.http.login(username="analyst", password="pass")
        # Only include the last 10 days
        date_from = (timezone.now() - timedelta(days=10)).date().isoformat()
        resp = self.http.get(
            f"/reports/participant/{self.client_file.pk}/analysis/?date_from={date_from}"
        )
        self.assertEqual(resp.status_code, 200)
        content = resp.content.decode()
        self.assertIn('"value": 7.0', content)
        self.assertNotIn('"value": 3.0', content)

    def test_analysis_3m_filter_excludes_old_data(self):
        """3-month filter should exclude data older than 90 days."""
        from apps.notes.models import MetricValue, ProgressNote, ProgressNoteTarget

        # Create a metric value backdated > 90 days ago
        old_note = ProgressNote.objects.create(
            client_file=self.client_file, author=self.user,
            backdate=timezone.now() - timedelta(days=120),
        )
        old_pnt = ProgressNoteTarget.objects.create(
            progress_note=old_note, plan_target=self.target,
        )
        MetricValue.objects.create(
            metric_def=self.metric, progress_note_target=old_pnt, value="1",
        )

        self.http.login(username="analyst", password="pass")
        resp = self.http.get(
            f"/reports/participant/{self.client_file.pk}/analysis/?timeframe=3m"
        )
        self.assertEqual(resp.status_code, 200)
        content = resp.content.decode()
        # The 120-day-old value=1.0 should be excluded
        self.assertNotIn('"value": 1.0', content)
        # The 5-day-old value=7.0 should still be present
        self.assertIn('"value": 7.0', content)

    def test_analysis_6m_filter_excludes_old_data(self):
        """6-month filter should exclude data older than 180 days."""
        from apps.notes.models import MetricValue, ProgressNote, ProgressNoteTarget

        # Create a metric value backdated > 180 days ago
        old_note = ProgressNote.objects.create(
            client_file=self.client_file, author=self.user,
            backdate=timezone.now() - timedelta(days=200),
        )
        old_pnt = ProgressNoteTarget.objects.create(
            progress_note=old_note, plan_target=self.target,
        )
        MetricValue.objects.create(
            metric_def=self.metric, progress_note_target=old_pnt, value="2",
        )

        self.http.login(username="analyst", password="pass")
        resp = self.http.get(
            f"/reports/participant/{self.client_file.pk}/analysis/?timeframe=6m"
        )
        self.assertEqual(resp.status_code, 200)
        content = resp.content.decode()
        # The 200-day-old value=2.0 should be excluded
        self.assertNotIn('"value": 2.0', content)
        # The 5-day-old value=7.0 should still be present
        self.assertIn('"value": 7.0', content)

    def test_analysis_invalid_timeframe_returns_all(self):
        """Invalid timeframe value should return all data (no crash)."""
        self.http.login(username="analyst", password="pass")
        resp = self.http.get(
            f"/reports/participant/{self.client_file.pk}/analysis/?timeframe=invalid"
        )
        self.assertEqual(resp.status_code, 200)
        content = resp.content.decode()
        # Both data points should still be present
        self.assertIn('"value": 3.0', content)
        self.assertIn('"value": 7.0', content)


class QuarterRangeTests(SimpleTestCase):
    """get_quarter_range() must return correct date boundaries for each fiscal quarter."""

    def test_q1_apr_jun(self):
        date_from, date_to = get_quarter_range(1, 2025)
        self.assertEqual(date_from, date(2025, 4, 1))
        self.assertEqual(date_to, date(2025, 6, 30))

    def test_q2_jul_sep(self):
        date_from, date_to = get_quarter_range(2, 2025)
        self.assertEqual(date_from, date(2025, 7, 1))
        self.assertEqual(date_to, date(2025, 9, 30))

    def test_q3_oct_dec(self):
        date_from, date_to = get_quarter_range(3, 2025)
        self.assertEqual(date_from, date(2025, 10, 1))
        self.assertEqual(date_to, date(2025, 12, 31))

    def test_q4_crosses_calendar_year(self):
        """Q4 of FY 2025-26 should be Jan 1 – Mar 31 of the *next* calendar year."""
        date_from, date_to = get_quarter_range(4, 2025)
        self.assertEqual(date_from, date(2026, 1, 1))
        self.assertEqual(date_to, date(2026, 3, 31))

    def test_invalid_quarter_raises(self):
        with self.assertRaises(KeyError):
            get_quarter_range(5, 2025)


class QuarterChoicesTests(SimpleTestCase):
    """get_quarter_choices() must return valid choices working backwards."""

    def test_returns_8_choices_by_default(self):
        choices = get_quarter_choices()
        self.assertEqual(len(choices), 8)

    def test_all_values_have_correct_format(self):
        choices = get_quarter_choices()
        for value, label in choices:
            self.assertRegex(value, r"^Q[1-4]-\d{4}$")

    def test_date_ranges_are_valid(self):
        """Every choice value should parse to a valid 3-month date range."""
        choices = get_quarter_choices()
        for value, _label in choices:
            q_str, fy_str = value.split("-")
            q_num = int(q_str[1:])
            fy_year = int(fy_str)
            date_from, date_to = get_quarter_range(q_num, fy_year)
            self.assertLess(date_from, date_to)


# ---------------------------------------------------------------------------
# Aggregation engine tests (Fix #7)
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# All Programs option tests (REP-ALL-PROGS1)
# ---------------------------------------------------------------------------


@override_settings(FIELD_ENCRYPTION_KEY=TEST_KEY)
class AllProgramsFormChoicesTest(TestCase):
    """The 'All Programs' option should appear only when user has > 1 program."""

    databases = {"default", "audit"}

    def setUp(self):
        import konote.encryption as enc_module
        enc_module._fernet = None

        from apps.auth_app.models import User
        from apps.programs.models import Program, UserProgramRole

        self.user = User.objects.create_user(
            username="multi_pm", password="pass", display_name="Multi PM"
        )
        self.program_a = Program.objects.create(name="Housing")
        self.program_b = Program.objects.create(name="Employment")
        UserProgramRole.objects.create(
            user=self.user, program=self.program_a, role=ROLE_PROGRAM_MANAGER, status="active"
        )
        UserProgramRole.objects.create(
            user=self.user, program=self.program_b, role=ROLE_PROGRAM_MANAGER, status="active"
        )

        # A user with only one program
        self.single_user = User.objects.create_user(
            username="single_pm", password="pass", display_name="Single PM"
        )
        UserProgramRole.objects.create(
            user=self.single_user, program=self.program_a, role=ROLE_PROGRAM_MANAGER, status="active"
        )

    def tearDown(self):
        import konote.encryption as enc_module
        enc_module._fernet = None

    def test_all_programs_shown_for_multi_program_user(self):
        """User with 2+ programs sees the 'All Programs' choice."""
        from apps.reports.forms import MetricExportForm

        form = MetricExportForm(user=self.user)
        choice_values = [v for v, _label in form.fields["program"].choices]
        self.assertIn(MetricExportForm.ALL_PROGRAMS_VALUE, choice_values)

    def test_all_programs_hidden_for_single_program_user(self):
        """User with only 1 program should NOT see 'All Programs'."""
        from apps.reports.forms import MetricExportForm

        form = MetricExportForm(user=self.single_user)
        choice_values = [v for v, _label in form.fields["program"].choices]
        self.assertNotIn(MetricExportForm.ALL_PROGRAMS_VALUE, choice_values)

@override_settings(FIELD_ENCRYPTION_KEY=TEST_KEY)
class AllProgramsCleanProgramTest(TestCase):
    """clean_program() must handle the sentinel, empty, valid, and invalid values."""

    databases = {"default", "audit"}

    def setUp(self):
        import konote.encryption as enc_module
        enc_module._fernet = None

        from apps.auth_app.models import User
        from apps.plans.models import MetricDefinition
        from apps.programs.models import Program, UserProgramRole

        self.user = User.objects.create_user(
            username="val_pm", password="pass", display_name="Val PM"
        )
        self.program_a = Program.objects.create(name="Housing")
        self.program_b = Program.objects.create(name="Employment")
        UserProgramRole.objects.create(
            user=self.user, program=self.program_a, role=ROLE_PROGRAM_MANAGER, status="active"
        )
        UserProgramRole.objects.create(
            user=self.user, program=self.program_b, role=ROLE_PROGRAM_MANAGER, status="active"
        )
        # Create metric for form validation to pass
        self.metric = MetricDefinition.objects.create(
            name="Score", min_value=0, max_value=10, unit="pts",
            definition="Test", category="general",
        )

    def tearDown(self):
        import konote.encryption as enc_module
        enc_module._fernet = None

    def test_all_programs_sentinel_returns_none(self):
        """Selecting '__all__' returns None (sentinel for all programs)."""
        from apps.reports.forms import MetricExportForm

        form = MetricExportForm(
            data={
                "program": MetricExportForm.ALL_PROGRAMS_VALUE,
                "metrics": [str(self.metric.pk)],
                "period": "2025",
                "format": "csv",
                "recipient": "Test Recipient",
                "recipient_reason": "Testing",
            },
            user=self.user,
        )
        self.assertTrue(form.is_valid(), form.errors)
        self.assertIsNone(form.cleaned_data["program"])
        self.assertTrue(form.is_all_programs)

    def test_valid_program_returns_program_instance(self):
        """Selecting a valid program pk returns the Program object."""
        from apps.reports.forms import MetricExportForm

        form = MetricExportForm(
            data={
                "program": str(self.program_a.pk),
                "metrics": [str(self.metric.pk)],
                "period": "2025",
                "format": "csv",
                "recipient": "Test Recipient",
                "recipient_reason": "Testing",
            },
            user=self.user,
        )
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["program"], self.program_a)
        self.assertFalse(form.is_all_programs)

    def test_empty_program_raises_validation_error(self):
        """Empty program selection raises a validation error."""
        from apps.reports.forms import MetricExportForm

        form = MetricExportForm(
            data={
                "program": "",
                "metrics": [str(self.metric.pk)],
                "period": "2025",
                "format": "csv",
                "recipient": "Test Recipient",
                "recipient_reason": "Testing",
            },
            user=self.user,
        )
        self.assertFalse(form.is_valid())
        self.assertIn("program", form.errors)

    def test_invalid_program_pk_raises_validation_error(self):
        """Non-existent program pk raises a validation error."""
        from apps.reports.forms import MetricExportForm

        form = MetricExportForm(
            data={
                "program": "99999",
                "metrics": [str(self.metric.pk)],
                "period": "2025",
                "format": "csv",
                "recipient": "Test Recipient",
                "recipient_reason": "Testing",
            },
            user=self.user,
        )
        self.assertFalse(form.is_valid())
        self.assertIn("program", form.errors)

    def test_inaccessible_program_raises_validation_error(self):
        """Program the user does NOT have a role for raises a validation error."""
        from apps.auth_app.models import User
        from apps.programs.models import Program, UserProgramRole
        from apps.reports.forms import MetricExportForm

        # Create a third program user has NO role for
        other_program = Program.objects.create(name="Other")

        form = MetricExportForm(
            data={
                "program": str(other_program.pk),
                "metrics": [str(self.metric.pk)],
                "period": "2025",
                "format": "csv",
                "recipient": "Test Recipient",
                "recipient_reason": "Testing",
            },
            user=self.user,
        )
        self.assertFalse(form.is_valid())
        self.assertIn("program", form.errors)


@override_settings(FIELD_ENCRYPTION_KEY=TEST_KEY)
class ComplianceSummaryUnitTests(TestCase):
    """Tests for get_compliance_summary() — privacy compliance board summary."""

    databases = {"default", "audit"}

    def setUp(self):
        import konote.encryption as enc_module
        enc_module._fernet = None

        from apps.auth_app.models import User
        from apps.clients.models import ClientFile

        self.user = User.objects.create_user(
            username="compliance_tester", password="pass", display_name="Tester"
        )
        self.client_file = ClientFile()
        self.client_file.first_name = "Test"
        self.client_file.last_name = "Compliance"
        self.client_file.save()

    def tearDown(self):
        import konote.encryption as enc_module
        enc_module._fernet = None

    def test_compliance_summary_no_requests(self):
        """Returns 'No privacy requests' when count is 0."""
        from apps.reports.export_engine import get_compliance_summary

        result = get_compliance_summary(
            start_date=date(2025, 1, 1),
            end_date=date(2025, 12, 31),
        )
        self.assertIn("No privacy requests", result["summary_text"])
        self.assertNotIn("completed_count", result)

    def test_compliance_summary_completed_count_and_avg(self):
        """Returns correct completed count and average days."""
        from apps.clients.models import ErasureRequest
        from apps.reports.export_engine import get_compliance_summary

        # Create a completed erasure request (10 days to process)
        er = ErasureRequest.objects.create(
            client_file=self.client_file,
            client_pk=self.client_file.pk,
            requested_by=self.user,
            requested_by_display="Tester",
            status="anonymised",
            reason_category="client_requested",
            request_reason="Test reason",
            erasure_tier="anonymise",
        )
        # Override auto_now_add for requested_at
        from django.utils import timezone as tz
        req_time = tz.now() - timedelta(days=10)
        ErasureRequest.objects.filter(pk=er.pk).update(
            requested_at=req_time,
            completed_at=tz.now(),
        )

        result = get_compliance_summary(
            start_date=date(2025, 1, 1),
            end_date=date(2030, 12, 31),
        )
        self.assertEqual(result["completed_count"], 1)
        self.assertIsNotNone(result["avg_processing_days"])
        self.assertGreaterEqual(result["avg_processing_days"], 9)
        self.assertLessEqual(result["avg_processing_days"], 11)

    def test_compliance_summary_flags_overdue(self):
        """Flags overdue requests correctly (> 30 days)."""
        from apps.clients.models import ErasureRequest
        from apps.reports.export_engine import get_compliance_summary

        # Create a completed erasure request that took 45 days (overdue)
        er = ErasureRequest.objects.create(
            client_file=self.client_file,
            client_pk=self.client_file.pk,
            requested_by=self.user,
            requested_by_display="Tester",
            status="anonymised",
            reason_category="client_requested",
            request_reason="Test reason",
            erasure_tier="anonymise",
        )
        from django.utils import timezone as tz
        req_time = tz.now() - timedelta(days=45)
        ErasureRequest.objects.filter(pk=er.pk).update(
            requested_at=req_time,
            completed_at=tz.now(),
        )

        result = get_compliance_summary(
            start_date=date(2025, 1, 1),
            end_date=date(2030, 12, 31),
        )
        self.assertEqual(result["overdue_count"], 1)
        self.assertFalse(result["all_within_deadline"])
        self.assertIn("exceeded", result["summary_text"])

    def test_compliance_summary_pending_at_end(self):
        """Includes pending-at-period-end count."""
        from apps.clients.models import ErasureRequest
        from apps.reports.export_engine import get_compliance_summary

        # Create a pending request within the period
        er = ErasureRequest.objects.create(
            client_file=self.client_file,
            client_pk=self.client_file.pk,
            requested_by=self.user,
            requested_by_display="Tester",
            status="pending",
            reason_category="client_requested",
            request_reason="Test reason",
            erasure_tier="anonymise",
        )
        from django.utils import timezone as tz
        ErasureRequest.objects.filter(pk=er.pk).update(
            requested_at=tz.now() - timedelta(days=5),
        )

        result = get_compliance_summary(
            start_date=date(2025, 1, 1),
            end_date=date(2030, 12, 31),
        )
        self.assertEqual(result["pending_at_end"], 1)
        self.assertIn("pending", result["summary_text"])


@override_settings(FIELD_ENCRYPTION_KEY=TEST_KEY)
class ComplianceBannerIntegrationTests(TestCase):
    """Integration tests for the privacy compliance banner on the executive dashboard."""

    databases = {"default", "audit"}

    def setUp(self):
        import konote.encryption as enc_module
        enc_module._fernet = None

        from apps.auth_app.models import User
        from apps.clients.models import ClientFile, ClientProgramEnrolment
        from apps.programs.models import Program, UserProgramRole

        self.http = HttpClient()

        self.prog = Program.objects.create(name="Banner Test Prog", colour_hex="#10B981")

        # Executive user
        self.executive = User.objects.create_user(
            username="banner_exec", password="pass", is_admin=False,
        )
        UserProgramRole.objects.create(
            user=self.executive, program=self.prog, role=ROLE_EXECUTIVE,
        )

        # Create a client enrolled in the program
        self.client_file = ClientFile()
        self.client_file.first_name = "Banner"
        self.client_file.last_name = "Test"
        self.client_file.status = "active"
        self.client_file.save()
        ClientProgramEnrolment.objects.create(
            client_file=self.client_file, program=self.prog, status="active",
        )

    def tearDown(self):
        import konote.encryption as enc_module
        enc_module._fernet = None

    def test_compliance_banner_shown_when_pending(self):
        """Banner appears when there are pending erasure requests."""
        from apps.clients.models import ErasureRequest

        ErasureRequest.objects.create(
            client_file=self.client_file,
            client_pk=self.client_file.pk,
            requested_by=self.executive,
            requested_by_display="Banner Exec",
            status="pending",
            reason_category="client_requested",
            request_reason="Test banner",
            erasure_tier="anonymise",
        )

        self.http.login(username="banner_exec", password="pass")
        resp = self.http.get("/participants/executive/")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "privacy-compliance-banner")
        self.assertContains(resp, "Privacy Action Required")

    def test_compliance_banner_hidden_when_empty(self):
        """Banner does not appear when nothing is pending."""
        self.http.login(username="banner_exec", password="pass")
        resp = self.http.get("/participants/executive/")
        self.assertEqual(resp.status_code, 200)
        self.assertNotContains(resp, "privacy-compliance-banner")


@override_settings(FIELD_ENCRYPTION_KEY=TEST_KEY)
class ClientInsightsPartialTest(TestCase):
    """Tests for the participant-level insights HTMX partial (goal status view)."""

    databases = {"default", "audit"}

    def setUp(self):
        import konote.encryption as enc_module
        enc_module._fernet = None

        from apps.auth_app.models import User
        from apps.clients.models import ClientFile, ClientProgramEnrolment
        from apps.notes.models import ProgressNote, ProgressNoteTarget
        from apps.plans.models import PlanSection, PlanTarget
        from apps.programs.models import Program, UserProgramRole

        self.http = HttpClient()
        self.user = User.objects.create_user(
            username="worker", password="pass", display_name="Worker"
        )
        self.program = Program.objects.create(name="Support")
        UserProgramRole.objects.create(
            user=self.user, program=self.program, role=ROLE_STAFF, status="active"
        )
        self.client_file = ClientFile()
        self.client_file.first_name = "Goal"
        self.client_file.last_name = "Status"
        self.client_file.save()
        ClientProgramEnrolment.objects.create(
            client_file=self.client_file, program=self.program, status="active"
        )

        section = PlanSection.objects.create(
            client_file=self.client_file, name="Wellbeing", program=self.program,
        )
        self.target = PlanTarget.objects.create(
            plan_section=section, client_file=self.client_file, name="Community",
        )

        # Create two notes with different descriptors
        note1 = ProgressNote.objects.create(
            client_file=self.client_file, author=self.user,
            backdate=timezone.now() - timedelta(days=30),
        )
        ProgressNoteTarget.objects.create(
            progress_note=note1, plan_target=self.target,
            progress_descriptor="holding",
        )
        note2 = ProgressNote.objects.create(
            client_file=self.client_file, author=self.user,
            backdate=timezone.now() - timedelta(days=5),
        )
        ProgressNoteTarget.objects.create(
            progress_note=note2, plan_target=self.target,
            progress_descriptor="good_place",
        )

    def tearDown(self):
        import konote.encryption as enc_module
        enc_module._fernet = None

    def _url(self):
        return f"/reports/participant/{self.client_file.pk}/insights/"

    def test_unauthenticated_redirects(self):
        resp = self.http.get(self._url())
        self.assertEqual(resp.status_code, 302)

    def test_unauthorised_user_gets_403(self):
        from apps.auth_app.models import User
        User.objects.create_user(username="nobody", password="pass", display_name="Nobody")
        self.http.login(username="nobody", password="pass")
        resp = self.http.get(self._url())
        self.assertEqual(resp.status_code, 403)

    def test_happy_path_shows_goal_status(self):
        self.http.login(username="worker", password="pass")
        resp = self.http.get(self._url())
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "How they")
        self.assertContains(resp, "In a good place")

    def test_shows_previous_descriptor_when_changed(self):
        self.http.login(username="worker", password="pass")
        resp = self.http.get(self._url())
        self.assertContains(resp, "was:")
        self.assertContains(resp, "Holding steady")

    def test_empty_client_shows_empty_state(self):
        from apps.clients.models import ClientFile, ClientProgramEnrolment
        empty_cf = ClientFile()
        empty_cf.first_name = "Empty"
        empty_cf.last_name = "Client"
        empty_cf.save()
        ClientProgramEnrolment.objects.create(
            client_file=empty_cf, program=self.program, status="active"
        )
        self.http.login(username="worker", password="pass")
        resp = self.http.get(f"/reports/participant/{empty_cf.pk}/insights/")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "No notes recorded")


# ────────────────────────────────────────────────────────────────────
# Multi-program report tests
# ────────────────────────────────────────────────────────────────────
