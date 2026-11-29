import django.db.models.deletion
import django.db.models.functions.text
from django.conf import settings
from django.db import migrations, models

# model name -> (key fields, Wine field, is M2M)
VOCAB = {
    "Size": (("name",), "size", False),
    "Grape": (("name",), "grapes", True),
    "Region": (("name",), "region", False),
    "Appellation": (("name",), "appellation", False),
    "Vineyard": (("name", "country", "region"), "vineyard", True),
    "FoodPairing": (("name",), "food_pairings", True),
    "Attribute": (("name",), "attributes", True),
    "Source": (("name",), "source", True),
}


def _key(row, fields):
    return tuple(
        row[f].casefold() if isinstance(row[f], str) else row[f] for f in fields
    )


def merge_vocab(apps, schema_editor):
    Wine = apps.get_model("wine", "Wine")
    for model_name, (fields, wine_field, is_m2m) in VOCAB.items():
        Model = apps.get_model("wine", model_name)
        keepers = {}
        remap = {}
        rows = Model.objects.order_by(
            models.F("user_id").asc(nulls_first=True), "pk"
        ).values("pk", *fields)
        for row in rows:
            key = _key(row, fields)
            if key in keepers:
                remap[row["pk"]] = keepers[key]
            else:
                keepers[key] = row["pk"]
        if not remap:
            continue
        if is_m2m:
            Through = getattr(Wine, wine_field).through
            column = f"{Model._meta.model_name}_id"
            for old, new in remap.items():
                links = Through.objects.filter(**{column: old})
                existing = set(
                    Through.objects.filter(**{column: new}).values_list(
                        "wine_id", flat=True
                    )
                )
                links.filter(wine_id__in=existing).delete()
                links.update(**{column: new})
        else:
            for old, new in remap.items():
                Wine.objects.filter(**{f"{wine_field}_id": old}).update(
                    **{f"{wine_field}_id": new}
                )
        Model.objects.filter(pk__in=remap).delete()


def _rename(model_name):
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


def _lower_unique(model_name, name, *extra):
    return migrations.AddConstraint(
        model_name=model_name,
        constraint=models.UniqueConstraint(
            django.db.models.functions.text.Lower("name"), *extra, name=name
        ),
    )


class Migration(migrations.Migration):

    dependencies = [
        ("wine", "0025_remove_vintage_price"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.RemoveConstraint(model_name="size", name="unique size"),
        migrations.RemoveConstraint(model_name="grape", name="unique grape"),
        migrations.RemoveConstraint(model_name="region", name="unique region"),
        migrations.RemoveConstraint(
            model_name="appellation", name="unique appellation"
        ),
        migrations.RemoveConstraint(model_name="vineyard", name="unique vineyard"),
        migrations.RemoveConstraint(
            model_name="foodpairing", name="unique food pairing"
        ),
        migrations.RemoveConstraint(model_name="attribute", name="unique attributes"),
        migrations.RemoveConstraint(model_name="source", name="unique source"),
        migrations.RunPython(merge_vocab, migrations.RunPython.noop),
        *_rename("size"),
        *_rename("grape"),
        *_rename("region"),
        *_rename("appellation"),
        *_rename("vineyard"),
        *_rename("foodpairing"),
        *_rename("attribute"),
        *_rename("source"),
        migrations.AddConstraint(
            model_name="size",
            constraint=models.UniqueConstraint(fields=("name",), name="unique size"),
        ),
        _lower_unique("grape", "unique grape"),
        _lower_unique("region", "unique region"),
        _lower_unique("appellation", "unique appellation"),
        _lower_unique("vineyard", "unique vineyard", "country", "region"),
        _lower_unique("foodpairing", "unique food pairing"),
        _lower_unique("attribute", "unique attributes"),
        _lower_unique("source", "unique source"),
    ]
