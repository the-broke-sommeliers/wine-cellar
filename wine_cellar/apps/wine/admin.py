from django.contrib import admin

from wine_cellar.apps.cellar.models import CellarWine
from wine_cellar.apps.wine.models import (
    Attribute,
    FoodPairing,
    Grape,
    Size,
    Source,
    Vineyard,
    Vintage,
    VintageNote,
    Wine,
)

VINTAGE_FIELDS = [
    "year",
    "abv",
    "barcode",
    "drink_by",
    "ai_tasting_notes",
    "created_by",
]


class VintageInline(admin.TabularInline):
    model = Vintage
    extra = 0
    # A wine must always keep at least one vintage - VintageDeleteView
    # enforces this in the app views, mirror it here so the admin can't
    # delete the inline down to zero.
    min_num = 1
    validate_min = True
    fields = VINTAGE_FIELDS
    readonly_fields = ["created_by"]


class CellarWineInline(admin.TabularInline):
    model = CellarWine
    extra = 0
    fields = ["cellar", "added_by", "added"]
    readonly_fields = ["added"]


@admin.register(Wine)
class WineAdmin(admin.ModelAdmin):
    list_display = ["name", "created_by"]
    fields = [
        "name",
        "created_by",
        "location",
        "region",
        "appellation",
        "vineyard",
        "source",
        "grapes",
        "attributes",
    ]
    inlines = [CellarWineInline, VintageInline]


class VintageNoteInline(admin.TabularInline):
    model = VintageNote
    extra = 0
    fields = ["user", "rating", "comment", "tasting_notes"]


@admin.register(Vintage)
class VintageAdmin(admin.ModelAdmin):
    list_display = ["wine", "year", "barcode", "created_by"]
    search_fields = ["wine__name", "barcode"]
    fields = ["wine", *VINTAGE_FIELDS]
    inlines = [VintageNoteInline]


class VocabAdmin(admin.ModelAdmin):
    list_display = ["name", "created_by"]
    fields = ["name", "created_by"]
    search_fields = ["name"]


for model in (Size, Grape, FoodPairing, Source, Attribute):
    admin.site.register(model, VocabAdmin)


@admin.register(Vineyard)
class VineyardAdmin(VocabAdmin):
    list_display = ["name", "country", "created_by"]
    fields = ["name", "website", "country", "region", "created_by"]
