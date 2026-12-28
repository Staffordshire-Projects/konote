"""Encrypt text typed about people. See konote/encrypt_columns.py.

IMPORTANT: Back up the database before running this migration.
"""
from django.db import migrations

from konote.encrypt_columns import encrypt_columns
from konote.fields import EncryptedTextField

FIELDS = [
    ("plansection", "status_reason", EncryptedTextField(blank=True, default="")),
]


class Migration(migrations.Migration):

    dependencies = [
        ("plans", "0030_add_action_steps_to_plantarget"),
    ]

    operations = encrypt_columns("plans", FIELDS)
