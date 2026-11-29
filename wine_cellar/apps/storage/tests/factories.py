import random

import factory
from factory.django import DjangoModelFactory

from wine_cellar.apps.storage.models import (
    Storage,
    StorageItem,
    StorageItemEvent,
    StorageItemEventType,
    StorageLabel,
)
from wine_cellar.apps.user.tests.factories import UserFactory
from wine_cellar.apps.wine.tests.factories import VintageFactory


def _default_cellar(user):
    from wine_cellar.apps.cellar.scoping import default_cellar

    return default_cellar(user)


class StorageFactory(DjangoModelFactory):
    """``user`` is a convenience: the creator, and the storage goes into
    their personal cellar unless ``cellar`` is given."""

    class Meta:
        model = Storage

    class Params:
        user = factory.SubFactory(UserFactory)

    name = factory.Faker("name")
    location = factory.Faker("address")
    rows = random.randint(1, 10)
    columns = random.randint(1, 10)
    created_by = factory.SelfAttribute("user")
    cellar = factory.LazyAttribute(lambda o: _default_cellar(o.user))


class StorageItemFactory(DjangoModelFactory):
    """Lists the bottle's wine in the storage's cellar, like the views do."""

    class Meta:
        model = StorageItem

    class Params:
        user = factory.LazyAttribute(lambda o: o.storage.created_by)

    storage = factory.SubFactory(StorageFactory)
    vintage = factory.SubFactory(VintageFactory)
    created_by = factory.SelfAttribute("user")

    @classmethod
    def _create(cls, model_class, *args, **kwargs):
        from wine_cellar.apps.cellar.models import CellarWine

        obj = super()._create(model_class, *args, **kwargs)
        CellarWine.objects.get_or_create(
            cellar_id=obj.storage.cellar_id, wine_id=obj.vintage.wine_id
        )
        return obj


class StorageItemEventFactory(DjangoModelFactory):
    class Meta:
        model = StorageItemEvent

    storage_item = factory.SubFactory(StorageItemFactory)
    vintage = factory.LazyAttribute(
        lambda o: o.storage_item.vintage if o.storage_item else None
    )
    wine = factory.LazyAttribute(lambda o: o.vintage.wine if o.vintage else None)
    wine_name = factory.LazyAttribute(lambda o: o.wine.name if o.wine else "")
    vintage_year = factory.LazyAttribute(
        lambda o: o.vintage.year if o.vintage else None
    )
    event_type = StorageItemEventType.ADDED

    class Params:
        user = factory.SubFactory(UserFactory)

    created_by = factory.SelfAttribute("user")
    cellar = factory.LazyAttribute(
        lambda o: (
            o.storage_item.storage.cellar if o.storage_item else _default_cellar(o.user)
        )
    )


class StorageLabelFactory(DjangoModelFactory):
    class Meta:
        model = StorageLabel

    storage = factory.SubFactory(StorageFactory)
    axis = "row"
    index = 1
    name = factory.Faker("word")

    class Params:
        user = factory.SubFactory(UserFactory)

    created_by = factory.SelfAttribute("user")
