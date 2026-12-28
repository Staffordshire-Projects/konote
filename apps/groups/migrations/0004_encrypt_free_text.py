"""Encrypt text typed about people. See konote/encrypt_columns.py.

IMPORTANT: Back up the database before running this migration.
"""
from django.db import migrations

from konote.encrypt_columns import encrypt_columns
from konote.fields import EncryptedCharField

FIELDS = [
    ("groupmembership", "member_name", EncryptedCharField(blank=True, default="", max_length=255)),
]


class Migration(migrations.Migration):

    dependencies = [
        ("groups", "0003_merge_20260208_2027"),
    ]

    operations = encrypt_columns("groups", FIELDS)
