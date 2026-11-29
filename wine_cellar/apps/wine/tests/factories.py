import random

import factory
from factory import post_generation
from factory.django import DjangoModelFactory, ImageField

from wine_cellar.apps.user.tests.factories import UserFactory
from wine_cellar.apps.wine.models import (
    Appellation,
    Attribute,
    FoodPairing,
    Grape,
    Region,
    Size,
    Source,
    Vineyard,
    Vintage,
    VintageNote,
    Wine,
    WineImage,
    WineType,
)


class VocabFactory(DjangoModelFactory):
    class Meta:
        abstract = True

    class Params:
        user = None

    created_by = factory.SelfAttribute("user")


class GrapeFactory(VocabFactory):
    class Meta:
        model = Grape

    name = factory.Faker("name")


class RegionFactory(VocabFactory):
    class Meta:
        model = Region

    name = factory.Faker("name")


class AppellationFactory(VocabFactory):
    class Meta:
        model = Appellation

    name = factory.Faker("name")


class SizeFactory(VocabFactory):
    class Meta:
        model = Size
        django_get_or_create = ("name",)

    name = random.randint(0, 100)


class VineyardFactory(VocabFactory):
    class Meta:
        model = Vineyard

    name = factory.Faker("company")


class FoodPairingFactory(VocabFactory):
    class Meta:
        model = FoodPairing

    name = factory.Faker("name")


class AttributeFactory(VocabFactory):
    class Meta:
        model = Attribute

    name = factory.Faker("name")


class SourceFactory(VocabFactory):
    class Meta:
        model = Source

    name = factory.Faker("name")


def _default_cellar(user):
    from wine_cellar.apps.cellar.scoping import default_cellar

    return default_cellar(user) if user is not None else None


class WineFactory(DjangoModelFactory):
    """``user`` is a convenience: the creator, and the wine is listed in
    their personal cellar (or in ``cellar`` if given)."""

    class Meta:
        model = Wine
        skip_postgeneration_save = True

    class Params:
        user = factory.SubFactory(UserFactory)
        cellar = factory.LazyAttribute(lambda o: _default_cellar(o.user))

    created_by = factory.SelfAttribute("user")
    name = factory.Faker("name")
    wine_type = random.choice(WineType.choices)[0]
    country = "DE"

    @classmethod
    def _create(cls, model_class, *args, **kwargs):
        from wine_cellar.apps.cellar.models import CellarWine

        cellar = kwargs.pop("listed_in", None)
        obj = super()._create(model_class, *args, **kwargs)
        if cellar is not None:
            CellarWine.objects.get_or_create(cellar=cellar, wine=obj)
        return obj

    @classmethod
    def _build(cls, model_class, *args, **kwargs):
        kwargs.pop("listed_in", None)
        return super()._build(model_class, *args, **kwargs)

    listed_in = factory.SelfAttribute("cellar")

    @post_generation
    def grapes(obj, create, extracted, **kwargs):
        if not create:
            return
        if not extracted:
            grape = GrapeFactory()
            obj.grapes.add(grape)
        else:
            for grape in extracted:
                obj.grapes.add(grape)

    @post_generation
    def _create_default_vintage(obj, create, extracted, **kwargs):
        if not create or extracted is False:
            return
        if obj.vintages.exists():
            return
        VintageFactory(wine=obj, created_by=obj.created_by)


class VintageFactory(DjangoModelFactory):
    class Meta:
        model = Vintage

    class Params:
        user = None

    wine = factory.SubFactory(WineFactory, _create_default_vintage=False)
    created_by = factory.LazyAttribute(lambda v: v.user or v.wine.created_by)
    # Sequence, not random: avoids colliding with the "unique vintage"
    # (wine, year) constraint when a test creates several vintages for the
    # same wine without an explicit year.
    year = factory.Sequence(lambda n: 1900 + n)
    abv = 12.0


class WineImageFactory(DjangoModelFactory):
    class Meta:
        model = WineImage

    class Params:
        user = factory.SubFactory(UserFactory)

    image = ImageField()
    vintage = factory.SubFactory(VintageFactory)
    created_by = factory.SelfAttribute("user")


class VintageNoteFactory(DjangoModelFactory):
    class Meta:
        model = VintageNote

    vintage = factory.SubFactory(VintageFactory)
    user = factory.LazyAttribute(lambda n: n.vintage.wine.created_by)
