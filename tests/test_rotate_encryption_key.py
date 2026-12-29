"""Changing the encryption key, and what happens to text no key can open."""
from io import StringIO
from unittest.mock import patch

from cryptography.fernet import Fernet
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

import konote.encryption as enc_module
from apps.clients.models import ClientFile
from apps.tenants.models import Agency, TenantKey

OLD, NEW, OTHER = (Fernet.generate_key().decode() for _ in range(3))

COMMAND = "apps.auth_app.management.commands.rotate_encryption_key"


class KeyTestCase(TestCase):
    databases = {"default", "audit"}

    def setUp(self):
        self._override = None
        self.use(OLD)
        self.addCleanup(self.use, None)
        self.cf = self.client_file("Ann")

    def use(self, *keys):
        if self._override:
            self._override.disable()
        self._override = None
        if keys != (None,):
            self._override = override_settings(FIELD_ENCRYPTION_KEY=",".join(keys))
            self._override.enable()
        enc_module._fernet = None

    def client_file(self, name):
        cf = ClientFile()
        cf.first_name, cf.last_name, cf.birth_date = name, "Example", "2001-03-05"
        cf.save()
        return ClientFile.objects.get(pk=cf.pk)

    def rotate(self, **options):
        out = StringIO()
        with patch(f"{COMMAND}.PAUSE", 0):
            call_command("rotate_encryption_key", stdout=out, stderr=out, **options)
        return out.getvalue()

    def raw(self, cf):
        return bytes(ClientFile.objects.get(pk=cf.pk)._first_name_encrypted)


class ChangeKeyTests(KeyTestCase):
    def test_data_moves_to_the_new_key(self):
        self.use(NEW, OLD)
        self.assertEqual(ClientFile.objects.get(pk=self.cf.pk).first_name, "Ann")
        self.assertIn("Everything now uses the new key", self.rotate())
        self.use(NEW)
        self.assertEqual(ClientFile.objects.get(pk=self.cf.pk).first_name, "Ann")

    def test_running_again_moves_nothing(self):
        self.use(NEW, OLD)
        self.rotate()
        before = self.raw(self.cf)
        self.assertIn("0 values moved", self.rotate())
        self.assertEqual(self.raw(self.cf), before)

    def test_record_saved_from_an_older_copy_is_moved_too(self):
        """A page that read a record before the move saves it after."""
        self.use(NEW, OLD)
        old_copy = ClientFile.objects.get(pk=self.cf.pk)
        with patch(f"{COMMAND}.time.sleep") as pause:
            pause.side_effect = lambda _s: old_copy.save() if pause.call_count == 1 else None
            self.rotate()
        self.use(NEW)
        self.assertEqual(ClientFile.objects.get(pk=self.cf.pk).first_name, "Ann")

    def test_system_checks_accept_two_keys(self):
        from apps.audit.checks import check_encryption_key

        self.use(NEW, OLD)
        self.assertEqual(check_encryption_key(None), [])
        self.use(NEW, "not-a-key")
        self.assertEqual(len(check_encryption_key(None)), 1)

    def test_more_rows_than_one_batch(self):
        for number in range(105):
            self.client_file(f"Person {number}")
        self.use(NEW, OLD)
        self.rotate()
        self.use(NEW)
        self.assertFalse(ClientFile.objects.filter(pk__gt=0).count() - 106)
        self.assertNotIn("[DECRYPTION ERROR]", {c.first_name for c in ClientFile.objects.all()})

    def test_dry_run_changes_nothing(self):
        before = self.raw(self.cf)
        self.use(NEW, OLD)
        self.assertIn("Nothing was saved", self.rotate(dry_run=True))
        self.assertEqual(self.raw(self.cf), before)

    def test_refuses_unless_both_keys_are_in_use(self):
        for keys in ((OLD,), (OLD, OLD), (NEW, "not-a-key")):
            with self.subTest(keys=len(keys)):
                self.use(*keys)
                with self.assertRaises(CommandError):
                    self.rotate()

    def test_value_no_key_opens_is_reported_and_kept(self):
        lost = self.client_file("Lost")
        ciphertext = Fernet(OTHER.encode()).encrypt(b"Lost")
        ClientFile.objects.filter(pk=lost.pk).update(_first_name_encrypted=ciphertext)
        self.use(NEW, OLD)
        with self.assertRaisesMessage(CommandError, "1 values listed above cannot be opened"):
            self.rotate()
        self.assertEqual(self.raw(lost), ciphertext)
        self.use(NEW)
        self.assertEqual(ClientFile.objects.get(pk=self.cf.pk).first_name, "Ann")

    def test_agency_keys_on_a_shared_server_are_included(self):
        agency = Agency(name="A", schema_name="agency_a", short_code="a")
        agency.auto_create_schema = False
        agency.save()
        key = TenantKey.objects.create(
            tenant=agency, encrypted_key=Fernet(OLD.encode()).encrypt(OTHER.encode()))
        self.use(NEW, OLD)
        self.rotate()
        key.refresh_from_db()
        self.assertEqual(Fernet(NEW.encode()).decrypt(bytes(key.encrypted_key)), OTHER.encode())


class UnreadableTextTests(KeyTestCase):
    def test_saving_a_form_keeps_text_that_cannot_be_read(self):
        before = ClientFile.objects.get(pk=self.cf.pk)
        self.use(NEW)
        cf = ClientFile.objects.get(pk=self.cf.pk)
        cf.first_name, cf.birth_date = cf.first_name, None  # what the edit form sends back
        cf.last_name = "Newname"
        cf.save()
        self.assertEqual(ClientFile.objects.get(pk=cf.pk).last_name, "Newname")
        self.use(OLD, NEW)
        cf = ClientFile.objects.get(pk=cf.pk)
        self.assertEqual((cf.first_name, cf.birth_date), ("Ann", before.birth_date))

    def test_readable_text_can_still_be_cleared(self):
        self.cf.first_name = ""
        self.cf.save()
        self.assertEqual(self.raw(self.cf), b"")


class StartupCheckTests(KeyTestCase):
    def check(self):
        out = StringIO()
        call_command("check_encrypted_data", stdout=out, stderr=out)
        return out.getvalue()

    def test_right_key(self):
        self.assertIn("OK", self.check())

    def test_wrong_key_stops_the_start(self):
        self.use(OTHER)
        with self.assertRaisesMessage(CommandError, "is not the key"):
            self.check()

    def test_a_few_unreadable_values_do_not(self):
        for number in range(4):
            self.client_file(f"Person {number}")
        ClientFile.objects.filter(pk=self.cf.pk).update(
            _first_name_encrypted=Fernet(OTHER.encode()).encrypt(b"x"))
        self.assertIn("WARNING: 1 of", self.check())
