"""Single source of truth for what a user may see.

A wine is visible if it is linked to a cellar the user belongs to. Stock,
storages and history are visible only from the user's own cellars. Notes are
visible if they are the user's own or their author shares a cellar with the
user that links the wine.
"""

from django.db.models import Exists, OuterRef, Q

from wine_cellar.apps.cellar.models import Cellar, CellarMembership, CellarWine


def user_cellars(user):
    return Cellar.objects.filter(memberships__user=user)


def cellar_ids(user):
    if not user.is_authenticated:
        return []
    cached = getattr(user, "_cellar_ids", None)
    if cached is None:
        cached = list(
            CellarMembership.objects.filter(user=user).values_list(
                "cellar_id", flat=True
            )
        )
        user._cellar_ids = cached
    return cached


def forget_cellar_ids(user):
    if hasattr(user, "_cellar_ids"):
        del user._cellar_ids


def _scope(user, cellar):
    if cellar is not None:
        return [cellar.pk] if cellar.pk in cellar_ids(user) else []
    return cellar_ids(user)


def default_cellar(user):
    membership = (
        CellarMembership.objects.filter(user=user).select_related("cellar").first()
    )
    return membership.cellar if membership else None


def visible_wines(user, cellar=None):
    from wine_cellar.apps.wine.models import Wine

    return Wine.objects.filter(
        Exists(
            CellarWine.objects.filter(
                wine=OuterRef("pk"), cellar_id__in=_scope(user, cellar)
            )
        )
    )


def visible_vintages(user, cellar=None):
    from wine_cellar.apps.wine.models import Vintage

    return Vintage.objects.filter(
        Exists(
            CellarWine.objects.filter(
                wine=OuterRef("wine"), cellar_id__in=_scope(user, cellar)
            )
        )
    )


def visible_storages(user, cellar=None):
    from wine_cellar.apps.storage.models import Storage

    return Storage.objects.filter(cellar_id__in=_scope(user, cellar))


def visible_stock(user, cellar=None):
    from wine_cellar.apps.storage.models import StorageItem

    return StorageItem.objects.filter(storage__cellar_id__in=_scope(user, cellar))


def visible_events(user, cellar=None):
    from wine_cellar.apps.storage.models import StorageItemEvent

    return StorageItemEvent.objects.filter(cellar_id__in=_scope(user, cellar))


def visible_notes(user):
    from wine_cellar.apps.wine.models import VintageNote

    shared_cellar = CellarWine.objects.filter(
        wine=OuterRef("vintage__wine"), cellar_id__in=cellar_ids(user)
    ).filter(cellar__memberships__user=OuterRef("user"))
    return VintageNote.objects.filter(Q(user=user) | Exists(shared_cellar))


def wine_cellars_for(user, wine):
    """The user's cellars that list ``wine``."""
    return user_cellars(user).filter(wine_links__wine=wine)


def is_member(user, cellar):
    return cellar.pk in cellar_ids(user)


def link_wine(cellar, wine, user=None):
    link, _ = CellarWine.objects.get_or_create(
        cellar=cellar, wine=wine, defaults={"added_by": user}
    )
    return link


def can_see_all_cellars_of(user, wines):
    """True if every cellar any of ``wines`` is linked to is one of the
    user's cellars."""
    mine = set(cellar_ids(user))
    linked = set(
        CellarWine.objects.filter(wine__in=wines).values_list("cellar_id", flat=True)
    )
    return linked <= mine
