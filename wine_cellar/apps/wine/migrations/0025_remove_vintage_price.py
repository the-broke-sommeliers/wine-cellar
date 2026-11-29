from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("wine", "0024_vintagenote"),
        ("storage", "0014_copy_vintage_price_to_stock"),
    ]

    operations = [
        migrations.RemoveField(model_name="vintage", name="price"),
    ]
