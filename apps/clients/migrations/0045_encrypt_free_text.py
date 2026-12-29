"""Encrypt text typed about people. See konote/encrypt_columns.py.

IMPORTANT: Back up the database before running this migration.
"""
from django.db import migrations, models

from konote.encrypt_columns import encrypt_columns
from konote.fields import EncryptedTextField, raw_encrypted_values

FIELDS = [
    ("clientfile", "status_reason", EncryptedTextField(blank=True, default="")),
    ("clientfile", "consent_notes", EncryptedTextField(blank=True, default="")),
    ("consentevent", "notes", EncryptedTextField(blank=True, default="")),
    ("serviceepisode", "status_reason", EncryptedTextField(
        blank=True,
        default="",
        help_text="Why the status changed.",
    )),
    ("serviceepisodestatuschange", "reason", EncryptedTextField(
        blank=True,
        default="",
        help_text="Why the status changed.",
    )),
    ("clientaccessblock", "reason", EncryptedTextField(
        help_text="Why this block exists (e.g., conflict of interest, safety concern)",
    )),
    ("dvflagremovalrequest", "reason", EncryptedTextField(
        help_text="Explain why the DV safety flag should be removed.",
    )),
    ("dvflagremovalrequest", "review_note", EncryptedTextField(
        blank=True,
        default="",
        help_text="Reviewer's note on approval or rejection.",
    )),
    ("clientdetailvalue", "value", EncryptedTextField(blank=True, default="")),
    ("erasurerequest", "request_reason", EncryptedTextField(
        help_text="Why this data should be erased. Do not include client names.",
    )),
    ("erasureapproval", "review_notes", EncryptedTextField(blank=True, default="")),
]


def move_encrypted_answers(apps, schema_editor):
    """Answers to sensitive fields were already encrypted in their own column."""
    Answer = apps.get_model("clients", "ClientDetailValue")
    db = schema_editor.connection.alias
    for row in Answer.objects.using(db).exclude(_value_encrypted=b"").iterator():
        row.value = bytes(row._value_encrypted)  # Bytes are saved as they are
        row.save(update_fields=["value"])


def restore_encrypted_answers(apps, schema_editor):
    Answer = apps.get_model("clients", "ClientDetailValue")
    db = schema_editor.connection.alias
    with raw_encrypted_values():
        for row in Answer.objects.using(db).filter(field_def__is_sensitive=True).iterator():
            row._value_encrypted, row.value = row.value, ""
            row.save(update_fields=["_value_encrypted", "value"])



class Migration(migrations.Migration):

    dependencies = [
        ("clients", "0044_full_deletion_default"),
    ]

    operations = [
        *encrypt_columns("clients", FIELDS, before_drop=[
            migrations.RunPython(move_encrypted_answers, restore_encrypted_answers),
        ]),
        migrations.RemoveField("clientdetailvalue", "_value_encrypted"),
        migrations.AddField(
            "erasurerequest", "rejection_reason", EncryptedTextField(blank=True, default=""),
        ),
        migrations.AlterField("customfielddefinition", "is_sensitive", models.BooleanField(
            default=False,
            help_text="Leave this field out of reports about groups of people. All answers are encrypted.",
        )),
    ]
