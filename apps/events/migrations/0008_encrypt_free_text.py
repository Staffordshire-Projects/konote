"""Encrypt text typed about people. See konote/encrypt_columns.py.

IMPORTANT: Back up the database before running this migration.
"""
from django.db import migrations

from konote.encrypt_columns import encrypt_columns
from konote.fields import EncryptedCharField

FIELDS = [
    ("meeting", "location", EncryptedCharField(blank=True, max_length=255)),
    ("meeting", "reminder_status_reason", EncryptedCharField(blank=True, max_length=255)),
]


class Migration(migrations.Migration):

    dependencies = [
        ("events", "0007_encrypt_event_and_alert_text"),
    ]

    operations = encrypt_columns("events", FIELDS)
