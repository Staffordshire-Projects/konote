"""Tests for the automated theme engine (Tier 1 auto-link + Tier 2 AI processing)."""
from cryptography.fernet import Fernet

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

import konote.encryption as enc_module
from apps.clients.models import ClientFile, ClientProgramEnrolment
from apps.auth_app.constants import ROLE_STAFF
from apps.notes.models import (
    ProgressNote, SuggestionLink, SuggestionTheme, recalculate_theme_priority,
)
from apps.notes.theme_engine import (
    _extract_content_words,
    _find_note_id,
    try_auto_link_suggestion,
)
from apps.programs.models import Program, UserProgramRole

User = get_user_model()

TEST_KEY = Fernet.generate_key().decode()


def _create_participants(program, count):
    """Create enrolled participants to pass the privacy gate."""
    for i in range(count):
        cf = ClientFile.objects.create(
            _first_name_encrypted=b"", _last_name_encrypted=b"",
        )
        ClientProgramEnrolment.objects.create(
            client_file=cf, program=program, status="active",
        )


# ── Tier 1: Auto-Link Tests ────────────────────────────────────────


@override_settings(FIELD_ENCRYPTION_KEY=TEST_KEY, DEMO_MODE=True)
class Tier1AutoLinkTests(TestCase):
    """Test try_auto_link_suggestion() keyword matching."""

    databases = ["default", "audit"]

    def setUp(self):
        enc_module._fernet = None
        self.program = Program.objects.create(name="Test Program")
        self.user = User.objects.create_user(username="staff", password="pass")
        UserProgramRole.objects.create(
            user=self.user, program=self.program,
            role=ROLE_STAFF, status="active",
        )

        # Create a theme with keywords
        self.theme = SuggestionTheme.objects.create(
            program=self.program,
            name="Evening availability",
            description="Participants want evening sessions",
            keywords="evening, sessions, hours, schedule",
            source="ai_generated",
        )

    def _make_note(self, suggestion, priority="noted"):
        return ProgressNote.objects.create(
            client_file=ClientFile.objects.create(
                _first_name_encrypted=b"", _last_name_encrypted=b"",
            ),
            note_type="full",
            author=self.user,
            author_program=self.program,
            participant_suggestion=suggestion,
            suggestion_priority=priority,
        )

    def test_auto_link_matches_by_keywords(self):
        note = self._make_note("I wish there were evening sessions on a better schedule")
        linked = try_auto_link_suggestion(note)
        self.assertEqual(len(linked), 1)
        self.assertEqual(linked[0].pk, self.theme.pk)
        self.assertTrue(
            SuggestionLink.objects.filter(theme=self.theme, progress_note=note).exists()
        )

    def test_auto_link_requires_3_word_overlap(self):
        note = self._make_note("The evening was nice")
        linked = try_auto_link_suggestion(note)
        # "evening" overlaps but only 1 content word — should NOT link
        self.assertEqual(len(linked), 0)

    def test_auto_link_rejects_2_word_overlap(self):
        note = self._make_note("I wish there were evening sessions available")
        linked = try_auto_link_suggestion(note)
        # "evening" + "sessions" = 2 words — below 3-word threshold
        self.assertEqual(len(linked), 0)

    def test_auto_link_skips_addressed_themes(self):
        self.theme.status = "addressed"
        self.theme.save()
        note = self._make_note("More evening sessions please")
        linked = try_auto_link_suggestion(note)
        self.assertEqual(len(linked), 0)

    def test_auto_link_no_duplicates(self):
        note = self._make_note("Evening sessions would be great for my schedule")
        try_auto_link_suggestion(note)
        try_auto_link_suggestion(note)
        self.assertEqual(
            SuggestionLink.objects.filter(theme=self.theme, progress_note=note).count(),
            1,
        )

    def test_auto_link_recalculates_priority(self):
        self.assertEqual(self.theme.priority, "noted")
        note = self._make_note("Evening sessions urgently needed on the schedule", priority="urgent")
        try_auto_link_suggestion(note)
        self.theme.refresh_from_db()
        self.assertEqual(self.theme.priority, "urgent")

    def test_auto_link_skips_empty_suggestion(self):
        note = self._make_note("", priority="")
        linked = try_auto_link_suggestion(note)
        self.assertEqual(len(linked), 0)

    def test_auto_link_skips_no_program(self):
        note = ProgressNote.objects.create(
            client_file=ClientFile.objects.create(
                _first_name_encrypted=b"", _last_name_encrypted=b"",
            ),
            note_type="full",
            author=self.user,
            author_program=None,
            participant_suggestion="Evening sessions",
            suggestion_priority="noted",
        )
        linked = try_auto_link_suggestion(note)
        self.assertEqual(len(linked), 0)


@override_settings(FIELD_ENCRYPTION_KEY=TEST_KEY, DEMO_MODE=False)
class Tier1PrivacyGateTests(TestCase):
    """Test that the 15-participant privacy gate works for auto-linking."""

    databases = ["default", "audit"]

    def setUp(self):
        enc_module._fernet = None
        self.program = Program.objects.create(name="Small Program")
        self.user = User.objects.create_user(username="staff", password="pass")
        UserProgramRole.objects.create(
            user=self.user, program=self.program,
            role=ROLE_STAFF, status="active",
        )
        self.theme = SuggestionTheme.objects.create(
            program=self.program,
            name="Evening availability",
            keywords="evening, sessions, hours",
            source="ai_generated",
        )

    def test_privacy_gate_blocks_small_programs(self):
        # Only 5 participants — below threshold
        _create_participants(self.program, 5)
        note = ProgressNote.objects.create(
            client_file=ClientFile.objects.create(
                _first_name_encrypted=b"", _last_name_encrypted=b"",
            ),
            note_type="full",
            author=self.user,
            author_program=self.program,
            participant_suggestion="Evening sessions would help",
            suggestion_priority="noted",
        )
        linked = try_auto_link_suggestion(note)
        self.assertEqual(len(linked), 0)

    def test_privacy_gate_allows_large_programs(self):
        _create_participants(self.program, 16)
        note = ProgressNote.objects.create(
            client_file=ClientFile.objects.create(
                _first_name_encrypted=b"", _last_name_encrypted=b"",
            ),
            note_type="full",
            author=self.user,
            author_program=self.program,
            participant_suggestion="Evening sessions during better hours would help",
            suggestion_priority="noted",
        )
        linked = try_auto_link_suggestion(note)
        self.assertEqual(len(linked), 1)


# ── Tier 2: AI Theme Processing Tests ──────────────────────────────


# ── Helper Function Tests ───────────────────────────────────────────


class ExtractContentWordsTests(TestCase):
    """Test _extract_content_words helper."""

    def test_removes_stopwords(self):
        words = _extract_content_words("I want to have more evening sessions")
        self.assertNotIn("want", words)
        self.assertNotIn("more", words)
        self.assertIn("evening", words)
        self.assertIn("sessions", words)

    def test_removes_short_words(self):
        words = _extract_content_words("I am ok in it")
        self.assertEqual(len(words), 0)

    def test_lowercases(self):
        words = _extract_content_words("Evening Sessions Available")
        self.assertIn("evening", words)
        self.assertIn("sessions", words)
        self.assertIn("available", words)


class FindNoteIdTests(TestCase):
    """Test _find_note_id helper for quote-to-note matching."""

    def test_exact_match(self):
        qsm = {"exact text here": 42}
        self.assertEqual(_find_note_id("exact text here", qsm), 42)

    def test_substring_match_ai_truncated(self):
        qsm = {"This is a long quote about evening sessions": 42}
        self.assertEqual(_find_note_id("evening sessions", qsm), 42)

    def test_substring_match_original_in_ai(self):
        qsm = {"evening sessions": 42}
        self.assertEqual(
            _find_note_id("I said evening sessions to the staff", qsm), 42,
        )

    def test_no_match_returns_none(self):
        qsm = {"something else entirely": 42}
        self.assertIsNone(_find_note_id("no match", qsm))


# ── Language Detection Tests ──────────────────────────────────────────


class DetectLanguageTests(TestCase):
    """Test detect_language() EN/FR heuristic."""

    def test_english_text(self):
        from apps.reports.insights import detect_language
        text = "I really appreciate the support I have been getting from the program"
        self.assertEqual(detect_language(text), "en")

    def test_french_text(self):
        from apps.reports.insights import detect_language
        text = "Je suis très content du programme et je voudrais continuer avec les sessions"
        self.assertEqual(detect_language(text), "fr")

    def test_short_text_defaults_to_english(self):
        from apps.reports.insights import detect_language
        self.assertEqual(detect_language("merci"), "en")

    def test_empty_text_defaults_to_english(self):
        from apps.reports.insights import detect_language
        self.assertEqual(detect_language(""), "en")

    def test_mixed_but_mostly_french(self):
        from apps.reports.insights import detect_language
        text = "Le programme est très bien mais il faut plus de sessions le soir"
        self.assertEqual(detect_language(text), "fr")

    def test_english_with_french_loanwords(self):
        from apps.reports.insights import detect_language
        text = "The program has a certain je ne sais quoi but overall it works well for me"
        self.assertEqual(detect_language(text), "en")
