"""Migration steps that turn plain text columns into encrypted ones.

For each field: set the plain column aside, add the encrypted one, copy the
text across, then drop the plain column. Reversible with the same key.
"""
from django.db import migrations

BATCH = 500


def _copy(app_label, fields, source, target):
    """Return a migration function that moves text from one column to the other."""

    def run(apps, schema_editor):
        db = schema_editor.connection.alias
        by_model = {}
        for model_name, field in fields:
            by_model.setdefault(model_name, []).append(field)
        for model_name, names in by_model.items():
            model = apps.get_model(app_label, model_name)
            batch = []
            for obj in model.objects.using(db).order_by("pk").iterator(chunk_size=BATCH):
                changed = False
                for name in names:
                    text = getattr(obj, source(name))
                    if text:
                        setattr(obj, target(name), text)
                        # Blank it, so the old column holds nothing when dropped
                        setattr(obj, source(name), "")
                        changed = True
                if changed:
                    batch.append(obj)
                if len(batch) >= BATCH:
                    _save(model, db, batch, names, source, target)
                    batch = []
            _save(model, db, batch, names, source, target)

    return run


def _save(model, db, batch, names, source, target):
    if batch:
        columns = [f(n) for n in names for f in (source, target)]
        model.objects.using(db).bulk_update(batch, columns, batch_size=100)


def _plain(name):
    return f"{name}_plain"


def _same(name):
    return name


def encrypt_columns(app_label, fields, before_drop=()):
    """Return the operations that encrypt ``fields``: (model, name, new field)."""
    pairs = [(model, name) for model, name, _field in fields]
    operations = [migrations.RenameField(m, n, _plain(n)) for m, n in pairs]
    for model, name, field in fields:
        if field.has_default():
            operations.append(migrations.AddField(model, name, field))
        else:
            # Existing rows need something until the text is copied
            field.default = ""
            operations.append(migrations.AddField(model, name, field, preserve_default=False))
    operations.append(migrations.RunPython(
        _copy(app_label, pairs, _plain, _same),
        _copy(app_label, pairs, _same, _plain),
    ))
    operations.extend(before_drop)
    operations.extend(migrations.RemoveField(m, _plain(n)) for m, n in pairs)
    return operations
