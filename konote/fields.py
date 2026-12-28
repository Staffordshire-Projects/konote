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
from django.db.models.query_utils import DeferredAttribute

from konote.encryption import UNREADABLE, DecryptionError, decrypt_field, encrypt_field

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
        self = super().__new__(cls, UNREADABLE)
        self.ciphertext = ciphertext
        return self

    def __getnewargs__(self):
        return (self.ciphertext,)


class _KeepUnreadable(DeferredAttribute):
    """Attribute that keeps unreadable text until a new value is typed."""

    def __set__(self, instance, value):
        name = self.field.attname
        kept = instance.__dict__.get(name)
        if isinstance(kept, UnreadableText) and type(value) is str and value in ("", UNREADABLE):
            return
        instance.__dict__[name] = value


class EncryptedFieldMixin:
    """Encrypt on save, decrypt on load. Bytes are treated as ciphertext."""

    descriptor_class = _KeepUnreadable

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


def encrypted_fields():
    """Every encrypted field in KoNote, as ``[(model, [field names])]``.

    These are the fields above, any BinaryField whose name ends in
    ``_encrypted``, and the stored keys of agencies on a shared server. They
    are found automatically so that a new field is never left out of a key
    change.
    """
    from django.apps import apps

    found = []
    for model in apps.get_models():
        opts = model._meta
        if opts.proxy or not opts.managed:
            continue
        names = [
            f.name for f in opts.concrete_fields
            if isinstance(f, EncryptedFieldMixin)
            or (isinstance(f, models.BinaryField) and f.name.endswith(("_encrypted", "encrypted_key")))
        ]
        if names:
            found.append((model, names))
    return found
