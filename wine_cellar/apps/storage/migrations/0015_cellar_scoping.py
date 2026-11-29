import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def assign_cellars(apps, schema_editor):
    CellarMembership = apps.get_model("cellar", "CellarMembership")
    Storage = apps.get_model("storage", "Storage")
    StorageItemEvent = apps.get_model("storage", "StorageItemEvent")

    personal = {}
    for user_id, cellar_id in CellarMembership.objects.filter(role="owner").values_list(
        "user_id", "cellar_id"
    ):
        personal.setdefault(user_id, cellar_id)

    for storage in Storage.objects.all():
        cellar_id = personal.get(storage.user_id)
        if cellar_id is None:
            storage.delete()
            continue
        storage.cellar_id = cellar_id
        storage.save(update_fields=["cellar"])

    storage_cellars = dict(Storage.objects.values_list("pk", "cellar_id"))
    for event in StorageItemEvent.objects.select_related("storage_item"):
        cellar_id = None
        if event.storage_item_id:
            cellar_id = storage_cellars.get(event.storage_item.storage_id)
        if cellar_id is None:
            cellar_id = personal.get(event.user_id)
        if cellar_id is not None:
            event.cellar_id = cellar_id
            event.save(update_fields=["cellar"])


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
        ("storage", "0014_copy_vintage_price_to_stock"),
        ("cellar", "0002_personal_cellars"),
        ("wine", "0027_cellar_scoping"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="storage",
            name="cellar",
            field=models.ForeignKey(
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="storages",
                to="cellar.cellar",
            ),
        ),
        migrations.AddField(
            model_name="storageitemevent",
            name="cellar",
            field=models.ForeignKey(
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="events",
                to="cellar.cellar",
            ),
        ),
        migrations.RunPython(assign_cellars, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="storage",
            name="cellar",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="storages",
                to="cellar.cellar",
            ),
        ),
        *_created_by("storage"),
        *_created_by("storageitem"),
        *_created_by("storageitemevent"),
        *_created_by("storagelabel"),
    ]
