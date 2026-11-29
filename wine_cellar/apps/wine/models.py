from datetime import date, timedelta

import pycountry
from django.contrib.auth import get_user_model
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models.functions import Lower
from django.templatetags.static import static
from django.urls import reverse
from django.utils.formats import number_format
from django.utils.functional import cached_property
from django.utils.translation import gettext_lazy as _

from wine_cellar.apps.wine.utils import (  # noqa: F401
    user_directory_path,
    wine_directory_path,
)


class TimestampedModel(models.Model):
    created_by = models.ForeignKey(
        get_user_model(),
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    created = models.DateTimeField(auto_now_add=True)
    modified = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class WineType(models.TextChoices):
    WHITE = "WH", _("White")
    RED = "RE", _("Red")
    ROSE = "RO", _("Rose")
    SPARKLING = "SP", _("Sparkling")
    DESSERT = "DE", _("Dessert")
    FORTIFIED = "FO", _("Fortified")
    ORANGE = "OR", _("Orange")
    FEDERWEISSER = "FW", _("Federweisser")
    FEDERROTER = "FR", _("Federroter")


class Category(models.TextChoices):
    DRY = "DR", _("Dry")
    SEMI_DRY = "SD", _("Semi-Dry")
    MEDIUM_SWEET = "MS", _("Medium Sweet")
    SWEET = "SW", _("Sweet")
    FEINHERB = "FH", _("Feinherb")


class ImageType(models.TextChoices):
    FRONT = "FR", _("Front")
    BACK = "BA", _("Back")
    LABEL_FRONT = "LF", _("Label Front")
    LABEL_BACK = "LB", _("Label Back")


class Size(TimestampedModel):
    name = models.FloatField(verbose_name=_("Size"))

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["name"],
                name="unique size",
            )
        ]

    def __str__(self):
        return str(number_format(self.name, use_l10n=True))


class Grape(TimestampedModel):
    name = models.CharField(max_length=100, verbose_name=_("Grape"))

    class Meta:
        constraints = [
            models.UniqueConstraint(
                Lower("name"),
                name="unique grape",
            )
        ]

    def __str__(self):
        if self.name:
            return self.name
        return ""


class Region(TimestampedModel):
    name = models.CharField(max_length=100, verbose_name=_("Region"))

    class Meta:
        constraints = [
            models.UniqueConstraint(
                Lower("name"),
                name="unique region",
            )
        ]

    def __str__(self):
        return self.name


class Appellation(TimestampedModel):
    name = models.CharField(max_length=100, verbose_name=_("Appellation"))

    class Meta:
        constraints = [
            models.UniqueConstraint(
                Lower("name"),
                name="unique appellation",
            )
        ]

    def __str__(self):
        return self.name


class Vineyard(TimestampedModel):
    name = models.CharField(max_length=100)
    website = models.CharField(max_length=100, null=True)
    region = models.CharField(max_length=250, null=True)
    country = models.CharField(
        max_length=3,
        null=True,
        choices={country.alpha_2: country.name for country in pycountry.countries},
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                Lower("name"),
                "country",
                "region",
                name="unique vineyard",
            )
        ]

    def __str__(self):
        return self.name


class FoodPairing(TimestampedModel):
    name = models.CharField(max_length=100, verbose_name=_("Food"))

    class Meta:
        constraints = [
            models.UniqueConstraint(
                Lower("name"),
                name="unique food pairing",
            )
        ]

    def __str__(self):
        return self.name


class Attribute(TimestampedModel):
    name = models.CharField(max_length=100)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                Lower("name"),
                name="unique attributes",
            )
        ]

    def __str__(self):
        return self.name


class Source(TimestampedModel):
    name = models.CharField(max_length=250)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                Lower("name"),
                name="unique source",
            )
        ]

    def __str__(self):
        return self.name


class Wine(TimestampedModel):
    name = models.CharField(max_length=100)
    wine_type = models.CharField(max_length=2, choices=WineType)
    category = models.CharField(max_length=2, choices=Category, null=True)
    grapes = models.ManyToManyField(Grape)
    attributes = models.ManyToManyField(Attribute)
    food_pairings = models.ManyToManyField(FoodPairing)
    size = models.ForeignKey(Size, on_delete=models.SET_NULL, null=True)
    country = models.CharField(
        max_length=3,
        choices={country.alpha_2: country.name for country in pycountry.countries},
    )
    region = models.ForeignKey(Region, on_delete=models.SET_NULL, null=True)
    appellation = models.ForeignKey(Appellation, on_delete=models.SET_NULL, null=True)
    location = models.JSONField(max_length=500, null=True, blank=True)
    vineyard = models.ManyToManyField(Vineyard)
    source = models.ManyToManyField(Source)
    cellars = models.ManyToManyField(
        "cellar.Cellar", through="cellar.CellarWine", related_name="wines"
    )

    def get_absolute_url(self):
        return reverse("wine-detail", kwargs={"pk": self.pk})

    @cached_property
    def latest_vintage(self):
        prefetched = getattr(self, "_prefetched_vintages", None)
        if prefetched is not None:
            return prefetched[0] if prefetched else None
        return self.vintages.order_by("-year").first()

    @cached_property
    def vintage_years(self):
        prefetched = getattr(self, "_prefetched_vintages", None)
        if prefetched is not None:
            years = {v.year for v in prefetched if v.year is not None}
        else:
            years = set(self.vintages.exclude(year=None).values_list("year", flat=True))
        return sorted(years)

    @cached_property
    def vintage_years_display(self):
        """Years as one comma-separated string, collapsing each run of
        consecutive years into a range (e.g. "2004, 2007–2010, 2019")."""
        years = self.vintage_years
        if not years:
            return None
        parts = []
        start = prev = years[0]
        for year in years[1:]:
            if year == prev + 1:
                prev = year
                continue
            parts.append(str(start) if start == prev else f"{start}–{prev}")
            start = prev = year
        parts.append(str(start) if start == prev else f"{start}–{prev}")
        return ", ".join(parts)

    @cached_property
    def next_drink_by_vintage(self):
        """The vintage with the soonest "drink by" date, across all of the
        wine's vintages - the single, specific, actionable date to surface
        on the card. Matches the "Drink By" sort's framing (see
        WineListView.next_drink_by) that the most urgent vintage is the
        one that matters."""
        prefetched = getattr(self, "_prefetched_vintages", None)
        if prefetched is not None:
            candidates = [v for v in prefetched if v.drink_by is not None]
            if not candidates:
                return None
            return min(candidates, key=lambda v: v.drink_by)
        return self.vintages.exclude(drink_by=None).order_by("drink_by").first()

    @cached_property
    def get_vineyards(self):
        return "\n".join([str(vineyard) for vineyard in self.vineyard.all()])

    @cached_property
    def get_grapes(self):
        return ", ".join([str(grape) for grape in self.grapes.all()])

    @cached_property
    def get_sources(self):
        return ", ".join([str(s) for s in self.source.all()])

    @cached_property
    def get_attributes(self):
        return "\n".join([str(attribute) for attribute in self.attributes.all()])

    @cached_property
    def get_food_pairings(self):
        return "\n".join([str(pairing) for pairing in self.food_pairings.all()])

    @property
    def get_type(self):
        return WineType(self.wine_type).label

    @property
    def get_category(self):
        if self.category:
            return Category(self.category).label

    @cached_property
    def get_abv_range(self):
        aggregate = self.vintages.aggregate(
            min_abv=models.Min("abv"), max_abv=models.Max("abv")
        )
        min_abv, max_abv = aggregate["min_abv"], aggregate["max_abv"]
        if min_abv is None:
            return None
        if min_abv == max_abv:
            return f"{number_format(min_abv, use_l10n=True)}%"
        return (
            f"{number_format(min_abv, use_l10n=True)}"
            f"–{number_format(max_abv, use_l10n=True)}%"
        )

    @cached_property
    def total_stock(self):
        annotated = getattr(self, "total_stock_count", None)
        if annotated is not None:
            return annotated
        from wine_cellar.apps.storage.models import StorageItem

        return StorageItem.objects.filter(vintage__wine=self, deleted=False).count()

    @property
    def image(self):
        v = self.latest_vintage
        if v:
            return v.image
        return static("images/bottle.svg")

    @property
    def image_thumbnail(self):
        v = self.latest_vintage
        if v:
            return v.image_thumbnail
        return static("images/bottle.svg")

    @property
    def image_thumbnails(self):
        v = self.latest_vintage
        if v:
            return v.image_thumbnails
        return []

    @property
    def image_urls(self):
        v = self.latest_vintage
        if v:
            return v.image_urls
        return []

    @property
    def country_name(self):
        return pycountry.countries.get(alpha_2=self.country).name

    @property
    def country_icon(self):
        return pycountry.countries.get(alpha_2=self.country).flag


class Vintage(TimestampedModel):
    wine = models.ForeignKey(Wine, on_delete=models.CASCADE, related_name="vintages")
    year = models.PositiveIntegerField(
        validators=[MinValueValidator(1900)],
        null=True,
        blank=True,
    )
    abv = models.FloatField(null=True, blank=True)
    barcode = models.CharField(max_length=100, null=True, blank=True)
    drink_by = models.DateField(blank=True, null=True)
    ai_tasting_notes = models.TextField(blank=True)

    def __str__(self):
        return f"{self.wine.name} {self.year or _('N/V')}"

    @property
    def drink_by_warning_date(self):
        return date.today() + timedelta(days=30)

    @property
    def my_rating(self):
        """The viewer's rating, from the ``_my_notes`` prefetch (see
        latest_vintage_prefetch); None when not prefetched."""
        notes = getattr(self, "_my_notes", None)
        return notes[0].rating if notes else None

    @property
    def image(self):
        i = self.wineimage_set.first()
        if not i:
            return static("images/bottle.svg")
        return i.image.url

    @cached_property
    def image_thumbnail(self):
        # Prefer the Prefetch cache populated by WineListView.get_queryset()
        # over a fresh per-row query; falls back to a live lookup for views
        # (e.g. wine_detail.html) that don't prefetch it. hasattr, not
        # getattr(..., None): an empty prefetch result ([], falsy but real)
        # must not be mistaken for "wasn't prefetched at all".
        if hasattr(self, "_prefetched_front_images"):
            front = (
                self._prefetched_front_images[0]
                if self._prefetched_front_images
                else None
            )
        else:
            front = self.wineimage_set.filter(image_type=ImageType.FRONT).first()
        if not front:
            return static("images/bottle.svg")
        if front.thumbnail:
            return front.thumbnail.url
        # return normal image as fallback
        return front.image.url

    _IMAGE_ORDER = [
        ImageType.FRONT,
        ImageType.BACK,
        ImageType.LABEL_FRONT,
        ImageType.LABEL_BACK,
    ]

    @cached_property
    def _images_by_type(self):
        # Shared by image_thumbnails/image_urls so they don't each issue
        # their own wineimage_set.all() query for the same rows.
        return {img.image_type: img for img in self.wineimage_set.all()}

    @cached_property
    def image_thumbnails(self):
        result = []
        for image_type in self._IMAGE_ORDER:
            image = self._images_by_type.get(image_type)
            if image:
                src = image.thumbnail.url if image.thumbnail else image.image.url
                result.append(src)
        return result

    @cached_property
    def image_urls(self):
        # Full-size counterpart to image_thumbnails, same order/filtering -
        # lets the carousel resolve a full-size URL per index without
        # guessing one from a thumbnail filename.
        return [
            self._images_by_type[image_type].image.url
            for image_type in self._IMAGE_ORDER
            if image_type in self._images_by_type
        ]

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["wine", "year"],
                name="unique vintage",
            )
        ]


class VintageNote(models.Model):
    """One user's opinion of a vintage - kept off the shared record."""

    vintage = models.ForeignKey(Vintage, on_delete=models.CASCADE, related_name="notes")
    user = models.ForeignKey(
        get_user_model(), on_delete=models.CASCADE, related_name="vintage_notes"
    )
    rating = models.PositiveIntegerField(
        null=True,
        blank=True,
        validators=[MinValueValidator(0), MaxValueValidator(10)],
    )
    comment = models.TextField(blank=True)
    tasting_notes = models.TextField(blank=True)
    created = models.DateTimeField(auto_now_add=True)
    modified = models.DateTimeField(auto_now=True)

    FIELDS = ("rating", "comment", "tasting_notes")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["vintage", "user"], name="unique vintage note"
            )
        ]

    def __str__(self):
        return f"{self.vintage} by {self.user}"

    @property
    def is_empty(self):
        return self.rating is None and not self.comment and not self.tasting_notes


class WineImage(models.Model):
    image = models.ImageField(upload_to=wine_directory_path)
    thumbnail = models.ImageField(upload_to=wine_directory_path, blank=True, null=True)
    vintage = models.ForeignKey(Vintage, on_delete=models.CASCADE)
    created_by = models.ForeignKey(
        get_user_model(),
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    image_type = models.CharField(
        max_length=3, choices=ImageType, default=ImageType.FRONT
    )
