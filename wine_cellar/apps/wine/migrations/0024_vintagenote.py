import django.core.validators
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

NOTE_FIELDS = ("rating", "comment", "tasting_notes")


def copy_notes(apps, schema_editor):
    Vintage = apps.get_model("wine", "Vintage")
    VintageNote = apps.get_model("wine", "VintageNote")
    notes = []
    vintages = (
        Vintage.objects.exclude(rating=None, comment="", tasting_notes="")
        .select_related("wine")
        .iterator()
    )
    for vintage in vintages:
        user_id = vintage.user_id or vintage.wine.user_id
        if user_id is None:
            continue
        notes.append(
            VintageNote(
                vintage=vintage,
                user_id=user_id,
                rating=vintage.rating,
                comment=vintage.comment,
                tasting_notes=vintage.tasting_notes,
            )
        )
    VintageNote.objects.bulk_create(notes, batch_size=500)


def restore_notes(apps, schema_editor):
    VintageNote = apps.get_model("wine", "VintageNote")
    for note in VintageNote.objects.select_related("vintage").order_by("modified"):
        vintage = note.vintage
        if vintage.user_id in (None, note.user_id):
            vintage.rating = note.rating
            vintage.comment = note.comment
            vintage.tasting_notes = note.tasting_notes
            vintage.save(update_fields=list(NOTE_FIELDS))


class Migration(migrations.Migration):

    dependencies = [
        ("wine", "0023_vintage_tasting_notes"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="VintageNote",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "rating",
                    models.PositiveIntegerField(
                        blank=True,
                        null=True,
                        validators=[
                            django.core.validators.MinValueValidator(0),
                            django.core.validators.MaxValueValidator(10),
                        ],
                    ),
                ),
                ("comment", models.TextField(blank=True)),
                ("tasting_notes", models.TextField(blank=True)),
                ("created", models.DateTimeField(auto_now_add=True)),
                ("modified", models.DateTimeField(auto_now=True)),
                (
                    "user",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="vintage_notes",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "vintage",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="notes",
                        to="wine.vintage",
                    ),
                ),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(
                        fields=("vintage", "user"), name="unique vintage note"
                    )
                ],
            },
        ),
        migrations.RunPython(copy_notes, restore_notes),
        migrations.RemoveField(model_name="vintage", name="rating"),
        migrations.RemoveField(model_name="vintage", name="comment"),
        migrations.RemoveField(model_name="vintage", name="tasting_notes"),
    ]
