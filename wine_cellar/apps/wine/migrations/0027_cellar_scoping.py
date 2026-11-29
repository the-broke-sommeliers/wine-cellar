import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

import wine_cellar.apps.wine.utils


def _created_by(model_name):
    return [
        migrations.RenameField(
            model_name=model_name, old_name="user", new_name="created_by"
        ),
        migrations.AlterField(
            model_name=model_name,
            name="created_by",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="+",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
    ]


class Migration(migrations.Migration):

    dependencies = [
        ("wine", "0026_instance_wide_vocab"),
        ("cellar", "0002_personal_cellars"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.RemoveConstraint(model_name="wine", name="unique wine"),
        migrations.RemoveConstraint(model_name="vintage", name="unique vintage"),
        *_created_by("wine"),
        *_created_by("vintage"),
        *_created_by("wineimage"),
        migrations.AddConstraint(
            model_name="vintage",
            constraint=models.UniqueConstraint(
                fields=("wine", "year"), name="unique vintage"
            ),
        ),
        migrations.AddField(
            model_name="wine",
            name="cellars",
            field=models.ManyToManyField(
                related_name="wines",
                through="cellar.CellarWine",
                to="cellar.cellar",
            ),
        ),
        migrations.AlterField(
            model_name="wineimage",
            name="image",
            field=models.ImageField(
                upload_to=wine_cellar.apps.wine.utils.wine_directory_path
            ),
        ),
        migrations.AlterField(
            model_name="wineimage",
            name="thumbnail",
            field=models.ImageField(
                blank=True,
                null=True,
                upload_to=wine_cellar.apps.wine.utils.wine_directory_path,
            ),
        ),
    ]
