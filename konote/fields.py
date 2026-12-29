"""Model fields that encrypt text in the database.

Use these for anything typed about a person: answers, reasons, comments and
places. The attribute, forms and admin behave like ordinary text; only the
database column holds ciphertext.

    from konote.fields import EncryptedTextField

    class MyModel(models.Model):
        reason = EncryptedTextField(blank=True, default="")

Because the same text encrypts differently each time, a column cannot be
searched or sorted in the database. Only "is it empty" can be asked:
``filter(reason="")`` or ``exclude(reason="")``.
"""
from contextlib import contextmanager
from contextvars import ContextVar

from django.core.exceptions import FieldError
from django.db import models

from konote.encryption import DecryptionError, decrypt_field, encrypt_field

_raw_reads = ContextVar("konote_raw_encrypted_reads", default=False)


@contextmanager
def raw_encrypted_values():
    """Read encrypted fields as ciphertext, for key changes and checks."""
    token = _raw_reads.set(True)
    try:
        yield
    finally:
        _raw_reads.reset(token)


class UnreadableText(str):
    """Shown when text cannot be decrypted. Saving it keeps the ciphertext."""

    def __new__(cls, ciphertext):
        self = super().__new__(cls, "[DECRYPTION ERROR]")
        self.ciphertext = ciphertext
        return self

    def __getnewargs__(self):
        return (self.ciphertext,)


class EncryptedFieldMixin:
    """Encrypt on save, decrypt on load. Bytes are treated as ciphertext."""

    def get_internal_type(self):
        return "BinaryField"

    def from_db_value(self, value, expression, connection):
        if value is None:
            return None
        value = bytes(value)
        if _raw_reads.get():
            return value
        try:
            return decrypt_field(value)
        except DecryptionError:
            return UnreadableText(value)

    def get_db_prep_save(self, value, connection):
        if value is None or hasattr(value, "as_sql"):
            return value
        if isinstance(value, UnreadableText):
            value = value.ciphertext
        elif not isinstance(value, (bytes, memoryview)):
            value = encrypt_field(str(value))
        return connection.Database.Binary(bytes(value))

    def get_lookup(self, lookup_name):
        # A partial match would search ciphertext, so refuse it
        return super().get_lookup(lookup_name) if lookup_name in ("exact", "in", "isnull") else None

    def get_db_prep_value(self, value, connection, prepared=False):
        # Reached only by filters. Any other comparison would never match.
        if value is None:
            return None
        if value == "":
            return connection.Database.Binary(b"")
        raise FieldError(f"'{self.name}' is encrypted and can only be compared with an empty value.")


class EncryptedTextField(EncryptedFieldMixin, models.TextField):
    """A TextField whose column is encrypted."""


class EncryptedCharField(EncryptedFieldMixin, models.CharField):
    """A CharField whose column is encrypted. max_length applies to the text."""
