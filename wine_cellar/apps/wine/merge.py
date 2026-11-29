from django.db import transaction

from wine_cellar.apps.cellar.models import CellarWine
from wine_cellar.apps.storage.models import StorageItem, StorageItemEvent
from wine_cellar.apps.wine.models import VintageNote, WineImage

MERGE_FIELDS = (
    "name",
    "wine_type",
    "category",
    "country",
    "size",
    "region",
    "appellation",
    "location",
)
M2M_FIELDS = ("grapes", "attributes", "food_pairings", "vineyard", "source")
VINTAGE_FACTS = ("abv", "barcode", "drink_by", "ai_tasting_notes")


def _merge_notes(source, target):
    for note in VintageNote.objects.filter(vintage=source):
        existing = VintageNote.objects.filter(vintage=target, user=note.user).first()
        if existing is None:
            note.vintage = target
            note.save(update_fields=["vintage"])
            continue
        newer, older = (
            (note, existing) if note.modified > existing.modified else (existing, note)
        )
        comment = "\n\n".join(c for c in (newer.comment, older.comment) if c)
        tasting = "\n\n".join(
            t for t in (newer.tasting_notes, older.tasting_notes) if t
        )
        existing.rating = newer.rating if newer.rating is not None else older.rating
        existing.comment = comment
        existing.tasting_notes = tasting
        existing.save()
        note.delete()


def _merge_vintage(source, target):
    StorageItem.objects.filter(vintage=source).update(vintage=target)
    StorageItemEvent.objects.filter(vintage=source).update(
        vintage=target, wine=target.wine
    )
    target_types = set(
        WineImage.objects.filter(vintage=target).values_list("image_type", flat=True)
    )
    for image in WineImage.objects.filter(vintage=source):
        if image.image_type in target_types:
            image.image.delete(save=False)
            if image.thumbnail:
                image.thumbnail.delete(save=False)
            image.delete()
        else:
            image.vintage = target
            image.save(update_fields=["vintage"])
            target_types.add(image.image_type)
    _merge_notes(source, target)
    changed = []
    for field in VINTAGE_FACTS:
        if not getattr(target, field) and getattr(source, field):
            setattr(target, field, getattr(source, field))
            changed.append(field)
    source.delete()
    if changed:
        target.save(update_fields=changed)


def merge_wines(keeper, others, values=None):
    """Fold ``others`` into ``keeper``. ``values`` maps a field of
    MERGE_FIELDS to the wine whose value the merged record takes."""
    values = values or {}
    with transaction.atomic():
        for field, source in values.items():
            if field in MERGE_FIELDS and source.pk != keeper.pk:
                setattr(keeper, field, getattr(source, field))
        keeper.save()
        for other in others:
            for field in M2M_FIELDS:
                getattr(keeper, field).add(*getattr(other, field).all())
            for link in CellarWine.objects.filter(wine=other):
                CellarWine.objects.get_or_create(
                    cellar_id=link.cellar_id,
                    wine=keeper,
                    defaults={"added_by_id": link.added_by_id},
                )
            for vintage in list(other.vintages.all()):
                target = (
                    keeper.vintages.filter(year=vintage.year).first()
                    if vintage.year is not None
                    else None
                )
                if target is None:
                    vintage.wine = keeper
                    vintage.save(update_fields=["wine"])
                    StorageItemEvent.objects.filter(vintage=vintage).update(wine=keeper)
                else:
                    _merge_vintage(vintage, target)
            StorageItemEvent.objects.filter(wine=other).update(wine=keeper)
            other.delete()
    return keeper
