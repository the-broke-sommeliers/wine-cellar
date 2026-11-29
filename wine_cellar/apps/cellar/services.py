from django.db import transaction
from django.db.models import Count
from django.utils.translation import gettext as _

from wine_cellar.apps.cellar.models import (
    Cellar,
    CellarMembership,
    CellarWine,
    InvitationStatus,
    Role,
)
from wine_cellar.apps.cellar.scoping import forget_cellar_ids


def personal_cellar_name(user):
    return _("%(name)s's cellar") % {"name": user.get_username()}


def create_cellar(owner, name, currency=None, with_storage=True):
    from wine_cellar.apps.storage.models import Storage
    from wine_cellar.apps.user.models import UserSettings

    if not currency:
        currency = (
            UserSettings.objects.filter(user=owner)
            .values_list("currency", flat=True)
            .first()
        )
    with transaction.atomic():
        cellar = Cellar.objects.create(name=name, currency=currency or "EUR")
        CellarMembership.objects.create(cellar=cellar, user=owner, role=Role.OWNER)
        if with_storage:
            Storage.objects.create(
                cellar=cellar,
                created_by=owner,
                name=_("Default Shelf"),
                description=_("Default storage for wines"),
                location=_("Cellar"),
                rows=0,
                columns=0,
            )
    forget_cellar_ids(owner)
    return cellar


def delete_cellar(cellar):
    """Delete a cellar with its storages, stock and links. Wines that were
    only listed there are deleted too; wines listed elsewhere survive."""
    from wine_cellar.apps.wine.models import Wine

    with transaction.atomic():
        wine_ids = list(cellar.wine_links.values_list("wine_id", flat=True))
        cellar.delete()
        Wine.objects.filter(pk__in=wine_ids).annotate(
            links=Count("cellar_links")
        ).filter(links=0).delete()


def _promote_if_ownerless(cellar):
    if not cellar.memberships.filter(role=Role.OWNER).exists():
        successor = cellar.memberships.order_by("joined", "pk").first()
        if successor:
            successor.role = Role.OWNER
            successor.save(update_fields=["role"])


def remove_member(cellar, user, keep_one=True):
    """Remove ``user`` from ``cellar``. Deletes the cellar when it was the
    last member, promotes the longest-standing member when the last owner
    leaves. A user left without any cellar gets a new personal one."""
    with transaction.atomic():
        CellarMembership.objects.filter(cellar=cellar, user=user).delete()
        if not cellar.memberships.exists():
            delete_cellar(cellar)
        else:
            _promote_if_ownerless(cellar)
    forget_cellar_ids(user)
    if keep_one and not CellarMembership.objects.filter(user=user).exists():
        create_cellar(user, personal_cellar_name(user))


def release_user_cellars(user):
    """Called before a user is deleted."""
    for membership in list(CellarMembership.objects.filter(user=user)):
        remove_member(membership.cellar, user, keep_one=False)


def accept_invitation(invitation, user):
    with transaction.atomic():
        membership, created = CellarMembership.objects.get_or_create(
            cellar=invitation.cellar, user=user, defaults={"role": Role.MEMBER}
        )
        invitation.status = InvitationStatus.ACCEPTED
        invitation.accepted_by = user
        invitation.save(update_fields=["status", "accepted_by"])
    forget_cellar_ids(user)
    return membership


def _log(wine, cellar, user, event_type, vintage=None, storage_item=None, note=None):
    from wine_cellar.apps.storage.models import StorageItemEvent

    return StorageItemEvent(
        cellar=cellar,
        storage_item=storage_item,
        wine=wine,
        wine_name=wine.name,
        vintage=vintage,
        vintage_year=vintage.year if vintage else None,
        created_by=user,
        event_type=event_type,
        note=note,
    )


def add_wine_to_cellar(wine, cellar, user):
    from wine_cellar.apps.storage.models import StorageItemEventType

    link, created = CellarWine.objects.get_or_create(
        cellar=cellar, wine=wine, defaults={"added_by": user}
    )
    if created:
        _log(wine, cellar, user, StorageItemEventType.WINE_ADDED).save()
    return link, created


def remove_wine_from_cellar(wine, cellar, user, note=None):
    """Unlink ``wine`` from ``cellar``, removing that cellar's active bottles
    of it. Deletes the wine once no cellar lists it any more. Returns True
    if the wine itself was deleted."""
    from wine_cellar.apps.storage.models import (
        StorageItem,
        StorageItemEvent,
        StorageItemEventType,
    )

    with transaction.atomic():
        items = list(
            StorageItem.objects.filter(
                vintage__wine=wine, storage__cellar=cellar, deleted=False
            ).select_related("vintage")
        )
        StorageItemEvent.objects.bulk_create(
            _log(
                wine,
                cellar,
                user,
                StorageItemEventType.REMOVED,
                vintage=item.vintage,
                storage_item=item,
                note=note,
            )
            for item in items
        )
        StorageItem.objects.filter(pk__in=[item.pk for item in items]).update(
            deleted=True
        )
        _log(wine, cellar, user, StorageItemEventType.WINE_REMOVED).save()
        CellarWine.objects.filter(cellar=cellar, wine=wine).delete()
        if not CellarWine.objects.filter(wine=wine).exists():
            wine.delete()
            return True
    return False
