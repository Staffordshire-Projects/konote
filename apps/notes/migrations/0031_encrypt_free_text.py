"""Encrypt text typed about people. See konote/encrypt_columns.py.

IMPORTANT: Back up the database before running this migration.
"""
from django.db import migrations

from konote.encrypt_columns import encrypt_columns
from konote.fields import EncryptedTextField

FIELDS = [
    ("progressnote", "status_reason", EncryptedTextField(blank=True, default="")),
]


class Migration(migrations.Migration):

    dependencies = [
        ("notes", "0030_fhir_episode_link"),
    ]

    operations = encrypt_columns("notes", FIELDS)
