from wine_cellar.apps.cellar.scoping import visible_wines

WINE_MATCH_FIELDS = ("name", "wine_type", "size", "country")


def find_matching_wine(initial, user, case_insensitive=False, cellar=None):
    """The visible wine matching ``initial``'s name/type/size/country, or
    None if a field is missing or nothing matches. Exact, not fuzzy - only
    ``name`` may be matched case-insensitively."""
    if not all(field in initial for field in WINE_MATCH_FIELDS):
        return None
    name_lookup = {"name__iexact" if case_insensitive else "name": initial["name"]}
    return (
        visible_wines(user, cellar)
        .filter(
            wine_type=initial["wine_type"],
            size_id=initial["size"],
            country=initial["country"],
            **name_lookup,
        )
        .order_by("pk")
        .first()
    )


def duplicates_of(wine, queryset):
    return queryset.filter(
        name__iexact=wine.name,
        wine_type=wine.wine_type,
        size_id=wine.size_id,
        country=wine.country,
    ).exclude(pk=wine.pk)
