from django.db import migrations


def copy_price(apps, schema_editor):
    Vintage = apps.get_model("wine", "Vintage")
    StorageItem = apps.get_model("storage", "StorageItem")
    for vintage_id, price in Vintage.objects.exclude(price=None).values_list(
        "pk", "price"
    ):
        StorageItem.objects.filter(vintage_id=vintage_id, price=None).update(
            price=price
        )


class Migration(migrations.Migration):

    dependencies = [
        ("storage", "0013_alter_storageitemevent_event_type"),
        ("wine", "0024_vintagenote"),
    ]

    operations = [
        migrations.RunPython(copy_price, migrations.RunPython.noop),
    ]
