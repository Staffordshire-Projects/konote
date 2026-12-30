"""Delete a code mapping together with the metric, program or goal it describes.

It was SET_NULL, which the "exactly one" constraint refuses, so a goal with a
code could not have been deleted. Nothing changes in the database itself.
"""
import django.db.models.deletion
from django.db import migrations, models


def _cascade(name, to):
    return migrations.AlterField(
        model_name="taxonomymapping",
        name=name,
        field=models.ForeignKey(
            blank=True, null=True, on_delete=django.db.models.deletion.CASCADE,
            related_name="taxonomy_mappings", to=to,
        ),
    )


class Migration(migrations.Migration):

    dependencies = [
        ("admin_settings", "0011_taxonomy_exactly_one_fk_constraint"),
    ]

    operations = [
        _cascade("metric_definition", "plans.metricdefinition"),
        _cascade("program", "programs.program"),
        _cascade("plan_target", "plans.plantarget"),
    ]
