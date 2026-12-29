"""Encrypt text typed about people. See konote/encrypt_columns.py.

IMPORTANT: Back up the database before running this migration.
"""
from django.db import migrations

from konote.encrypt_columns import encrypt_columns
from konote.fields import EncryptedCharField

FIELDS = [
    ("communication", "subject", EncryptedCharField(blank=True, default="", max_length=255)),
]


class Migration(migrations.Migration):

    dependencies = [
        ("communications", "0006_staffmessage_is_urgent"),
    ]

    operations = encrypt_columns("communications", FIELDS)
