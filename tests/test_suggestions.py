"""Tests for the smallest program whose suggestions are grouped."""
from cryptography.fernet import Fernet
from django.test import TestCase, override_settings

from apps.clients.models import ClientFile, ClientProgramEnrolment
from apps.notes.theme_engine import _check_privacy_gate, get_participant_count
from apps.programs.models import Program
import konote.encryption as enc_module


TEST_KEY = Fernet.generate_key().decode()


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
