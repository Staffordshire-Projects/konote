"""Encrypt text typed about people. See konote/encrypt_columns.py.

IMPORTANT: Back up the database before running this migration.
"""
from django.db import migrations

from konote.encrypt_columns import encrypt_columns
from konote.fields import EncryptedTextField

FIELDS = [
    ("accessgrant", "justification", EncryptedTextField(
        help_text="Brief description of why access is needed.",
    )),
]


class Migration(migrations.Migration):

    dependencies = [
        ("auth_app", "0015_lte_export_grant"),
    ]

    operations = encrypt_columns("auth_app", FIELDS)
