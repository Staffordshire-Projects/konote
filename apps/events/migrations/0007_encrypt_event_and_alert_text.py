"""
Encrypt sensitive free text on events and alerts.

Fields encrypted:
- Event: title, description
- Alert: content, status_reason
- AlertCancellationRecommendation: assessment, review_note

Three-phase migration (same pattern as plans 0003):
1. Rename the plaintext columns to *_plaintext and add *_encrypted BinaryFields
2. Copy plaintext data into the encrypted fields
3. Remove the plaintext columns

IMPORTANT: Back up the database before running this migration.
"""
from django.db import migrations, models

FIELDS = {
    "Event": ["title", "description"],
    "Alert": ["content", "status_reason"],
    "AlertCancellationRecommendation": ["assessment", "review_note"],
}


def encrypt_existing_data(apps, schema_editor):
    """Encrypt existing plaintext values into the new binary fields."""
    from konote.encryption import encrypt_field

    for model_name, names in FIELDS.items():
        Model = apps.get_model("events", model_name)
        update_fields = [f"_{n}_encrypted" for n in names]
        count = 0
        for obj in Model.objects.all().iterator():
            for n in names:
                setattr(obj, f"_{n}_encrypted", encrypt_field(getattr(obj, f"{n}_plaintext") or ""))
            obj.save(update_fields=update_fields)
            count += 1
        if count:
            print(f"  Encrypted {count} {model_name} rows")


def decrypt_existing_data(apps, schema_editor):
    """Reverse: copy encrypted values back to plaintext fields."""
    from konote.encryption import decrypt_field

    for model_name, names in FIELDS.items():
        Model = apps.get_model("events", model_name)
        update_fields = [f"{n}_plaintext" for n in names]
        for obj in Model.objects.all().iterator():
            for n in names:
                setattr(obj, f"{n}_plaintext", decrypt_field(getattr(obj, f"_{n}_encrypted")))
            obj.save(update_fields=update_fields)


class Migration(migrations.Migration):

    dependencies = [
        ("events", "0006_srecategory_event_is_sre_event_sre_flagged_at_and_more"),
    ]

    operations = [
        # Phase 1: rename plaintext columns and add encrypted columns
        migrations.RenameField(
            model_name="event",
            old_name="title",
            new_name="title_plaintext",
        ),
        migrations.RenameField(
            model_name="event",
            old_name="description",
            new_name="description_plaintext",
        ),
        migrations.RenameField(
            model_name="alert",
            old_name="content",
            new_name="content_plaintext",
        ),
        migrations.RenameField(
            model_name="alert",
            old_name="status_reason",
            new_name="status_reason_plaintext",
        ),
        migrations.RenameField(
            model_name="alertcancellationrecommendation",
            old_name="assessment",
            new_name="assessment_plaintext",
        ),
        migrations.RenameField(
            model_name="alertcancellationrecommendation",
            old_name="review_note",
            new_name="review_note_plaintext",
        ),
        migrations.AddField(
            model_name="event",
            name="_title_encrypted",
            field=models.BinaryField(blank=True, default=b""),
        ),
        migrations.AddField(
            model_name="event",
            name="_description_encrypted",
            field=models.BinaryField(blank=True, default=b""),
        ),
        migrations.AddField(
            model_name="alert",
            name="_content_encrypted",
            field=models.BinaryField(blank=True, default=b""),
        ),
        migrations.AddField(
            model_name="alert",
            name="_status_reason_encrypted",
            field=models.BinaryField(blank=True, default=b""),
        ),
        migrations.AddField(
            model_name="alertcancellationrecommendation",
            name="_assessment_encrypted",
            field=models.BinaryField(blank=True, default=b""),
        ),
        migrations.AddField(
            model_name="alertcancellationrecommendation",
            name="_review_note_encrypted",
            field=models.BinaryField(blank=True, default=b""),
        ),
        # Phase 2: encrypt existing data
        migrations.RunPython(encrypt_existing_data, decrypt_existing_data),
        # Phase 3: remove plaintext columns
        migrations.RemoveField(
            model_name="event",
            name="title_plaintext",
        ),
        migrations.RemoveField(
            model_name="event",
            name="description_plaintext",
        ),
        migrations.RemoveField(
            model_name="alert",
            name="content_plaintext",
        ),
        migrations.RemoveField(
            model_name="alert",
            name="status_reason_plaintext",
        ),
        migrations.RemoveField(
            model_name="alertcancellationrecommendation",
            name="assessment_plaintext",
        ),
        migrations.RemoveField(
            model_name="alertcancellationrecommendation",
            name="review_note_plaintext",
        ),
    ]
