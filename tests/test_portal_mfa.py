"""Portal multi-factor sign-in (authenticator app codes).

Regression: the portal MFA views imported ``pyotp``, which is not installed,
so setting up or entering a code crashed with a server error. They now use
KoNote's built-in TOTP helpers.
"""
import base64
import hashlib
import hmac
import struct
import time

from cryptography.fernet import Fernet
from django.test import TestCase, override_settings
from django.utils import timezone

import konote.encryption as enc_module
from apps.admin_settings.models import FeatureToggle
from apps.clients.models import ClientFile
from apps.portal.models import ParticipantUser

TEST_KEY = Fernet.generate_key().decode()


def _totp_now(secret):
    """Independent RFC 6238 code for the current 30-second window."""
    key = base64.b32decode(secret + "=" * (-len(secret) % 8), casefold=True)
    msg = struct.pack(">Q", int(time.time()) // 30)
    h = hmac.new(key, msg, hashlib.sha1).digest()
    o = h[-1] & 0x0F
    return str((struct.unpack(">I", h[o:o + 4])[0] & 0x7FFFFFFF) % 1000000).zfill(6)


@override_settings(
    FIELD_ENCRYPTION_KEY=TEST_KEY,
    EMAIL_HASH_KEY="test-hash-key-portal-mfa",
)
class PortalMFATests(TestCase):
    databases = {"default", "audit"}

    def setUp(self):
        enc_module._fernet = None
        FeatureToggle.objects.update_or_create(
            feature_key="participant_portal", defaults={"is_enabled": True},
        )
        self.cf = ClientFile.objects.create(record_id="MFA-001", status="active")
        self.cf.first_name = "Portal"
        self.cf.save()
        self.participant = ParticipantUser.objects.create_participant(
            email="mfa@example.com",
            client_file=self.cf,
            display_name="Portal MFA",
            password="testpass123",
        )

    def tearDown(self):
        enc_module._fernet = None

    def _set_session(self, **values):
        session = self.client.session
        for key, value in values.items():
            session[key] = value
        session.save()

    def test_setup_generates_secret_and_qr_uri(self):
        self._set_session(_portal_participant_id=str(self.participant.pk))
        resp = self.client.post("/my/mfa/setup/")
        self.assertEqual(resp.status_code, 200)
        self.participant.refresh_from_db()
        secret = self.participant.totp_secret
        self.assertTrue(secret)
        self.assertEqual(self.participant.mfa_method, "totp")
        uri = resp.context["provisioning_uri"]
        self.assertTrue(uri.startswith("otpauth://totp/"))
        self.assertIn(f"secret={secret}", uri)

    def _start_mfa(self):
        self.participant.totp_secret = base64.b32encode(b"12345678901234567890").decode()
        self.participant.mfa_method = "totp"
        self.participant.save()
        self._set_session(
            _portal_mfa_pending_id=str(self.participant.pk),
            _portal_mfa_pending_at=timezone.now().isoformat(),
        )

    def test_correct_code_completes_sign_in(self):
        self._start_mfa()
        code = _totp_now(self.participant.totp_secret)
        resp = self.client.post("/my/mfa/verify/", {"code": code})
        self.assertRedirects(resp, "/my/", fetch_redirect_response=False)
        self.assertEqual(
            self.client.session.get("_portal_participant_id"), str(self.participant.pk),
        )

    def test_wrong_code_is_refused(self):
        self._start_mfa()
        right = _totp_now(self.participant.totp_secret)
        wrong = "000000" if right != "000000" else "111111"
        resp = self.client.post("/my/mfa/verify/", {"code": wrong})
        self.assertEqual(resp.status_code, 200)
        self.assertIsNone(self.client.session.get("_portal_participant_id"))

    def test_code_cannot_be_reused(self):
        self._start_mfa()
        code = _totp_now(self.participant.totp_secret)
        resp = self.client.post("/my/mfa/verify/", {"code": code})
        self.assertRedirects(resp, "/my/", fetch_redirect_response=False)

        # Sign out, start again, and replay the same code: refused.
        self.client.logout()
        self._start_mfa()
        resp = self.client.post("/my/mfa/verify/", {"code": code})
        self.assertEqual(resp.status_code, 200)
        self.assertIsNone(self.client.session.get("_portal_participant_id"))
