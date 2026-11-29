from django.conf import settings
from django.db import migrations


def create_personal_cellars(apps, schema_editor):
    User = apps.get_model(*settings.AUTH_USER_MODEL.split("."))
    UserSettings = apps.get_model("user", "UserSettings")
    Cellar = apps.get_model("cellar", "Cellar")
    CellarMembership = apps.get_model("cellar", "CellarMembership")
    CellarWine = apps.get_model("cellar", "CellarWine")
    Wine = apps.get_model("wine", "Wine")

    currencies = dict(UserSettings.objects.values_list("user_id", "currency"))
    for user in User.objects.order_by("pk").iterator():
        cellar = Cellar.objects.create(
            name=f"{user.username}'s cellar",
            currency=currencies.get(user.pk, "EUR"),
        )
        CellarMembership.objects.create(cellar=cellar, user=user, role="owner")
        CellarWine.objects.bulk_create(
            [
                CellarWine(cellar=cellar, wine_id=wine_id, added_by=user)
                for wine_id in Wine.objects.filter(user=user).values_list(
                    "pk", flat=True
                )
            ],
            batch_size=500,
        )


class Migration(migrations.Migration):

    dependencies = [
        ("cellar", "0001_initial"),
        ("user", "0007_usersettings_max_wines_per_row"),
    ]

    operations = [
        migrations.RunPython(create_personal_cellars, migrations.RunPython.noop),
    ]
