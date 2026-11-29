from http import HTTPStatus

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from wine_cellar.apps.cellar.models import Cellar, CellarMembership, CellarWine, Role
from wine_cellar.apps.cellar.scoping import (
    default_cellar,
    visible_notes,
    visible_stock,
    visible_wines,
)
from wine_cellar.apps.cellar.services import (
    delete_cellar,
    remove_member,
    remove_wine_from_cellar,
)
from wine_cellar.apps.storage.models import (
    Storage,
    StorageItem,
    StorageItemEvent,
    StorageItemEventType,
)
from wine_cellar.apps.wine.models import Vintage, VintageNote, Wine


@pytest.mark.django_db
def test_new_user_gets_personal_cellar_with_storage(user):
    cellar = default_cellar(user)
    assert cellar.memberships.get().role == Role.OWNER
    assert Storage.objects.filter(cellar=cellar).count() == 1


@pytest.mark.django_db
def test_wine_visible_through_shared_cellar_only(alice, bob, shared, wine_factory):
    private = wine_factory(user=alice)
    together = wine_factory(user=alice, cellar=shared)
    assert set(visible_wines(alice)) == {private, together}
    assert set(visible_wines(bob)) == {together}
    assert set(visible_wines(alice, cellar=shared)) == {together}


@pytest.mark.django_db
def test_stock_is_only_visible_from_own_cellars(
    client, alice, bob, shared, wine_factory, storage_item_factory
):
    wine = wine_factory(user=alice, cellar=shared)
    bobs_storage = Storage.objects.get(cellar=default_cellar(bob))
    item = storage_item_factory(storage=bobs_storage, vintage=wine.latest_vintage)
    assert item not in visible_stock(alice)
    assert item in visible_stock(bob)

    client.force_login(alice)
    r = client.get(reverse("wine-detail", kwargs={"pk": wine.pk}))
    assert r.status_code == HTTPStatus.OK
    assert list(r.context["stock"]) == []
    assert r.context["wine"].total_stock == 0

    client.force_login(bob)
    r = client.get(reverse("wine-detail", kwargs={"pk": wine.pk}))
    assert list(r.context["stock"]) == [item]
    assert r.context["wine"].total_stock == 1


@pytest.mark.django_db
def test_adding_stock_lists_wine_in_the_storages_cellar(
    client, alice, bob, shared, wine_factory
):
    wine = wine_factory(user=alice, cellar=shared)
    bobs_storage = Storage.objects.get(cellar=default_cellar(bob))
    client.force_login(bob)
    r = client.post(
        reverse("stock-add", kwargs={"pk": wine.latest_vintage.pk}),
        {"storage": bobs_storage.pk, "quantity": 2},
    )
    assert r.status_code == HTTPStatus.FOUND
    assert CellarWine.objects.filter(cellar=default_cellar(bob), wine=wine).exists()
    events = StorageItemEvent.objects.filter(cellar=default_cellar(bob))
    assert events.filter(event_type=StorageItemEventType.ADDED).count() == 2
    assert events.filter(event_type=StorageItemEventType.WINE_ADDED).count() == 1


@pytest.mark.django_db
def test_cannot_add_stock_to_storage_of_foreign_cellar(
    client, alice, bob, wine_factory
):
    wine = wine_factory(user=alice)
    bobs_storage = Storage.objects.get(cellar=default_cellar(bob))
    client.force_login(alice)
    r = client.post(
        reverse("stock-add", kwargs={"pk": wine.latest_vintage.pk}),
        {"storage": bobs_storage.pk},
    )
    assert r.status_code == HTTPStatus.OK
    assert r.context["form"].errors
    assert not StorageItem.objects.exists()


@pytest.mark.django_db
def test_removing_from_shared_cellar_keeps_partners_bottles(
    client, alice, bob, shared, wine_factory, storage_item_factory
):
    wine = wine_factory(user=alice, cellar=shared)
    bobs_storage = Storage.objects.get(cellar=default_cellar(bob))
    item = storage_item_factory(storage=bobs_storage, vintage=wine.latest_vintage)

    client.force_login(alice)
    r = client.post(reverse("wine-delete", kwargs={"pk": wine.pk}))
    assert r.status_code == HTTPStatus.FOUND

    wine.refresh_from_db()
    item.refresh_from_db()
    assert not item.deleted
    assert set(wine.cellars.all()) == {default_cellar(bob)}
    assert wine not in visible_wines(alice)
    assert wine in visible_wines(bob)


@pytest.mark.django_db
def test_delete_wine_listed_only_in_own_cellars_deletes_it(client, alice, wine_factory):
    wine = wine_factory(user=alice)
    client.force_login(alice)
    client.post(reverse("wine-delete", kwargs={"pk": wine.pk}))
    assert not Wine.objects.filter(pk=wine.pk).exists()


@pytest.mark.django_db
def test_remove_from_one_cellar_only(client, alice, shared, wine_factory):
    wine = wine_factory(user=alice)
    CellarWine.objects.create(cellar=shared, wine=wine)
    client.force_login(alice)
    r = client.get(
        reverse("wine-delete", kwargs={"pk": wine.pk}) + f"?cellar={shared.pk}"
    )
    assert r.context["survives"]
    client.post(reverse("wine-delete", kwargs={"pk": wine.pk}), {"cellar": shared.pk})
    assert set(wine.cellars.all()) == {default_cellar(alice)}


@pytest.mark.django_db
def test_vintage_delete_blocked_by_bottles_in_foreign_cellar(
    client, alice, bob, shared, wine_factory, vintage_factory, storage_item_factory
):
    wine = wine_factory(user=alice, cellar=shared)
    vintage = vintage_factory(wine=wine)
    storage_item_factory(
        storage=Storage.objects.get(cellar=default_cellar(bob)), vintage=vintage
    )
    client.force_login(alice)
    r = client.post(
        reverse("vintage-delete", kwargs={"wine_pk": wine.pk, "pk": vintage.pk})
    )
    assert r.status_code == HTTPStatus.OK
    assert r.context["form"].non_field_errors()
    assert Vintage.objects.filter(pk=vintage.pk).exists()


@pytest.mark.django_db
def test_notes_visible_to_co_members_only(
    alice, bob, user_factory, shared, wine_factory, vintage_note_factory
):
    carol = user_factory(username="carol")
    wine = wine_factory(user=alice, cellar=shared)
    vintage = wine.latest_vintage
    bobs = vintage_note_factory(vintage=vintage, user=bob, rating=6)
    carols = vintage_note_factory(vintage=vintage, user=carol, rating=2)
    assert set(visible_notes(alice)) == {bobs}
    assert carols in visible_notes(carol)
    assert bobs not in visible_notes(carol)

    remove_member(shared, bob)
    assert bobs not in visible_notes(alice)
    assert VintageNote.objects.filter(pk=bobs.pk).exists()


@pytest.mark.django_db
def test_detail_shows_own_and_others_ratings(
    client, alice, bob, shared, wine_factory, vintage_note_factory
):
    wine = wine_factory(user=alice, cellar=shared)
    vintage = wine.latest_vintage
    client.force_login(alice)

    vintage_note_factory(vintage=vintage, user=alice, rating=8)
    r = client.get(reverse("wine-detail", kwargs={"pk": wine.pk}))
    assert not r.context["ratings"].shows_average

    vintage_note_factory(vintage=vintage, user=bob, rating=5, comment="Too oaky")
    r = client.get(reverse("wine-detail", kwargs={"pk": wine.pk}))
    ratings = r.context["ratings"]
    assert ratings.shows_average
    assert ratings.average == 6.5
    assert ratings.count == 2
    detail_vintage = r.context["vintages"][0]
    assert detail_vintage.my_note.rating == 8
    assert [n.user for n in detail_vintage.other_notes] == [bob]
    assert "Too oaky" in r.content.decode()


@pytest.mark.django_db
def test_editing_rating_only_touches_own_note(
    client, alice, bob, shared, wine_factory, vintage_note_factory
):
    wine = wine_factory(user=alice, cellar=shared)
    vintage = wine.latest_vintage
    vintage_note_factory(vintage=vintage, user=alice, rating=8)
    client.force_login(bob)
    client.post(
        reverse("vintage-edit", kwargs={"wine_pk": wine.pk, "pk": vintage.pk}),
        {"year": vintage.year, "rating": 3},
    )
    assert vintage.notes.get(user=alice).rating == 8
    assert vintage.notes.get(user=bob).rating == 3


@pytest.mark.django_db
def test_list_sorts_by_my_rating(client, alice, wine_factory, vintage_note_factory):
    low = wine_factory(user=alice)
    high = wine_factory(user=alice)
    unrated = wine_factory(user=alice)
    vintage_note_factory(vintage=low.latest_vintage, user=alice, rating=2)
    vintage_note_factory(vintage=high.latest_vintage, user=alice, rating=9)
    client.force_login(alice)
    r = client.get(reverse("wine-list") + "?order=-my_rating")
    assert list(r.context["wines"]) == [high, low, unrated]


@pytest.mark.django_db
def test_last_member_leaving_deletes_cellar_and_its_only_wines(
    alice, shared, bob, wine_factory
):
    only_shared = wine_factory(user=alice, cellar=shared)
    also_personal = wine_factory(user=alice)
    CellarWine.objects.create(cellar=shared, wine=also_personal)
    remove_member(shared, bob)
    remove_member(shared, alice)
    assert not Cellar.objects.filter(pk=shared.pk).exists()
    assert not Wine.objects.filter(pk=only_shared.pk).exists()
    assert Wine.objects.filter(pk=also_personal.pk).exists()


@pytest.mark.django_db
def test_last_owner_leaving_promotes_member(alice, bob, shared):
    remove_member(shared, alice)
    assert shared.memberships.get().user == bob
    assert shared.memberships.get().role == Role.OWNER


@pytest.mark.django_db
def test_deleting_user_releases_cellars(alice, bob, shared):
    personal = default_cellar(alice)
    get_user_model().objects.filter(pk=alice.pk).first().delete()
    assert not Cellar.objects.filter(pk=personal.pk).exists()
    assert shared.memberships.get().user == bob
    assert shared.memberships.get().role == Role.OWNER


@pytest.mark.django_db
def test_remove_wine_logs_events_in_that_cellar(
    alice, shared, wine_factory, storage_factory, storage_item_factory
):
    wine = wine_factory(user=alice, cellar=shared)
    storage = storage_factory(user=alice, cellar=shared)
    storage_item_factory(storage=storage, vintage=wine.latest_vintage)
    assert remove_wine_from_cellar(wine, shared, alice) is True
    events = StorageItemEvent.objects.filter(cellar=shared)
    assert set(events.values_list("event_type", flat=True)) == {
        StorageItemEventType.REMOVED,
        StorageItemEventType.WINE_REMOVED,
    }


@pytest.mark.django_db
def test_delete_cellar_keeps_wines_listed_elsewhere(alice, shared, wine_factory):
    wine = wine_factory(user=alice)
    CellarWine.objects.create(cellar=shared, wine=wine)
    delete_cellar(shared)
    assert Wine.objects.filter(pk=wine.pk).exists()


@pytest.mark.django_db
def test_member_cannot_see_storage_of_foreign_cellar(client, alice, bob):
    client.force_login(alice)
    storage = Storage.objects.get(cellar=default_cellar(bob))
    r = client.get(reverse("storage-detail", kwargs={"pk": storage.pk}))
    assert r.status_code == HTTPStatus.NOT_FOUND


@pytest.mark.django_db
def test_member_can_manage_shared_storage(client, alice, bob, shared, storage_factory):
    storage = storage_factory(user=alice, cellar=shared, rows=0, columns=0)
    client.force_login(bob)
    r = client.get(reverse("storage-detail", kwargs={"pk": storage.pk}))
    assert r.status_code == HTTPStatus.OK


@pytest.mark.django_db
def test_history_shows_who_did_what(
    client, alice, bob, shared, wine_factory, storage_factory, storage_item_factory
):
    wine = wine_factory(user=alice, cellar=shared)
    storage = storage_factory(user=alice, cellar=shared, rows=0, columns=0)
    item = storage_item_factory(storage=storage, vintage=wine.latest_vintage)
    client.force_login(bob)
    client.post(reverse("stock-consume", kwargs={"pk": item.pk}))
    client.force_login(alice)
    r = client.get(reverse("stock-history"))
    event = r.context["events"][0]
    assert event.created_by == bob
    assert event.cellar == shared
    assert "bob" in r.content.decode()


@pytest.mark.django_db
def test_price_shown_in_cellar_currency(
    client, alice, shared, wine_factory, storage_factory, storage_item_factory
):
    shared.currency = "GBP"
    shared.save()
    wine = wine_factory(user=alice, cellar=shared)
    storage = storage_factory(user=alice, cellar=shared, rows=0, columns=0)
    storage_item_factory(storage=storage, vintage=wine.latest_vintage, price=20)
    client.force_login(alice)
    r = client.get(reverse("wine-detail", kwargs={"pk": wine.pk}))
    assert r.context["average_price"].endswith("£")


@pytest.mark.django_db
def test_membership_removal_is_effective_immediately(
    client, alice, bob, shared, wine_factory
):
    wine = wine_factory(user=alice, cellar=shared)
    client.force_login(bob)
    assert (
        client.get(reverse("wine-detail", kwargs={"pk": wine.pk})).status_code
        == HTTPStatus.OK
    )
    CellarMembership.objects.filter(cellar=shared, user=bob).delete()
    assert (
        client.get(reverse("wine-detail", kwargs={"pk": wine.pk})).status_code
        == HTTPStatus.NOT_FOUND
    )


@pytest.mark.django_db
def test_removed_member_without_other_cellars_gets_a_new_one(alice, bob, shared):
    delete_cellar(default_cellar(bob))
    remove_member(shared, bob)
    cellar = default_cellar(bob)
    assert cellar is not None
    assert cellar.memberships.get().role == Role.OWNER


@pytest.mark.django_db
def test_list_sorts_by_average_rating(
    client, alice, bob, shared, wine_factory, vintage_note_factory
):
    liked = wine_factory(user=alice, cellar=shared)
    meh = wine_factory(user=alice, cellar=shared)
    vintage_note_factory(vintage=liked.latest_vintage, user=bob, rating=9)
    vintage_note_factory(vintage=meh.latest_vintage, user=bob, rating=3)
    vintage_note_factory(vintage=meh.latest_vintage, user=alice, rating=5)
    client.force_login(alice)
    r = client.get(reverse("wine-list") + "?order=-avg_rating")
    wines = list(r.context["wines"])
    assert wines[:2] == [liked, meh]
    assert wines[0].avg_rating == 9
    assert wines[1].avg_rating == 4
    assert wines[1].my_rating == 5
