"""Encrypt text typed about people. See konote/encrypt_columns.py.

IMPORTANT: Back up the database before running this migration.
"""
from django.db import migrations

from konote.encrypt_columns import encrypt_columns
from konote.fields import EncryptedTextField

FIELDS = [
    ("registrationsubmission", "review_notes", EncryptedTextField(blank=True)),
]


class Migration(migrations.Migration):

    dependencies = [
        ("registration", "0002_encrypt_field_values_and_hmac_email_hash"),
    ]

    operations = encrypt_columns("registration", FIELDS)
