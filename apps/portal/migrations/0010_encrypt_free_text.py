"""Encrypt text typed about people. See konote/encrypt_columns.py.

IMPORTANT: Back up the database before running this migration.
"""
from django.db import migrations

from konote.encrypt_columns import encrypt_columns
from konote.fields import EncryptedCharField, EncryptedTextField

FIELDS = [
    ("participantuser", "display_name", EncryptedCharField(
        max_length=255,
        help_text="Preferred name shown in the portal UI.",
    )),
    ("correctionrequest", "staff_response", EncryptedTextField(
        blank=True,
        default="",
        help_text="Staff explanation of the correction outcome.",
    )),
    ("clientresourcelink", "title", EncryptedCharField(max_length=255)),
    ("clientresourcelink", "description", EncryptedTextField(blank=True, default="")),
]


class Migration(migrations.Migration):

    dependencies = [
        ("portal", "0009_participantuser_selfid_dismissed"),
    ]

    operations = encrypt_columns("portal", FIELDS)
