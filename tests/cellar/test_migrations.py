"""The data migrations that introduce cellars: per-user notes, stock
prices, instance-wide lookup vocab and personal cellars. Marked
`migration` like tests/wine/test_migrate_vintage_data.py; run them with
`make migration-tests`."""

from decimal import Decimal

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.migration]

_COMMON_SIZES = [0.1875, 0.375, 0.5, 0.75, 1.0, 1.5, 3.0, 4.5]

PRE_STATE = [
    ("wine", "0023_vintage_tasting_notes"),
    ("storage", "0013_alter_storageitemevent_event_type"),
    ("user", "0007_usersettings_max_wines_per_row"),
]
POST_STATE = [
    ("wine", "0027_cellar_scoping"),
    ("storage", "0015_cellar_scoping"),
    ("cellar", "0002_personal_cellars"),
]


@pytest.fixture(scope="module", autouse=True)
def _restore_reference_data(django_db_blocker):
    yield
    with django_db_blocker.unblock():
        from wine_cellar.apps.wine.models import Size

        for size in _COMMON_SIZES:
            Size.objects.get_or_create(name=size)


def _migrate(targets):
    executor = MigrationExecutor(connection)
    executor.migrate(targets)
    executor.loader.build_graph()
    return executor.loader.project_state(targets)


def test_cellar_migrations_move_data(migrator):
    # Reverse from head, so the new migrations' backward paths run too.
    old = _migrate(PRE_STATE)
    User = old.apps.get_model("auth", "User")
    UserSettings = old.apps.get_model("user", "UserSettings")
    Grape = old.apps.get_model("wine", "Grape")
    Wine = old.apps.get_model("wine", "Wine")
    Vintage = old.apps.get_model("wine", "Vintage")
    Storage = old.apps.get_model("storage", "Storage")
    StorageItem = old.apps.get_model("storage", "StorageItem")
    StorageItemEvent = old.apps.get_model("storage", "StorageItemEvent")

    alice = User.objects.create(username="alice")
    bob = User.objects.create(username="bob")
    UserSettings.objects.create(user=bob, currency="GBP")
    merlot_a = Grape.objects.create(name="Merlot", user=alice)
    merlot_b = Grape.objects.create(name="merlot", user=bob)
    syrah_b = Grape.objects.create(name="Syrah", user=bob)

    wine_a = Wine.objects.create(name="A", wine_type="RE", country="FR", user=alice)
    wine_a.grapes.add(merlot_a)
    wine_b = Wine.objects.create(name="B", wine_type="RE", country="FR", user=bob)
    wine_b.grapes.add(merlot_b, syrah_b)
    rated = Vintage.objects.create(
        wine=wine_a,
        user=alice,
        year=2019,
        rating=8,
        comment="Lovely",
        tasting_notes="Plum",
        price=Decimal("12.50"),
    )
    unrated = Vintage.objects.create(wine=wine_b, user=bob, year=2020)
    storage = Storage.objects.create(user=alice, name="Shelf", location="Cellar")
    bottle = StorageItem.objects.create(storage=storage, vintage=rated, user=alice)
    paid = StorageItem.objects.create(
        storage=storage, vintage=rated, user=alice, price=Decimal("9.00")
    )
    event = StorageItemEvent.objects.create(
        storage_item=bottle, wine=wine_a, wine_name="A", event_type="added", user=alice
    )
    wine_event = StorageItemEvent.objects.create(
        wine=wine_b, wine_name="B", event_type="wine_added", user=bob
    )

    new = _migrate(POST_STATE)
    Grape = new.apps.get_model("wine", "Grape")
    Wine = new.apps.get_model("wine", "Wine")
    VintageNote = new.apps.get_model("wine", "VintageNote")
    StorageItem = new.apps.get_model("storage", "StorageItem")
    Storage = new.apps.get_model("storage", "Storage")
    StorageItemEvent = new.apps.get_model("storage", "StorageItemEvent")
    Cellar = new.apps.get_model("cellar", "Cellar")
    CellarMembership = new.apps.get_model("cellar", "CellarMembership")
    CellarWine = new.apps.get_model("cellar", "CellarWine")

    # Notes move to a per-user VintageNote; empty vintages get none.
    note = VintageNote.objects.get()
    assert note.vintage_id == rated.pk
    assert note.user_id == alice.pk
    assert (note.rating, note.comment, note.tasting_notes) == (8, "Lovely", "Plum")
    assert not VintageNote.objects.filter(vintage_id=unrated.pk).exists()

    # The vintage price fills bottles without one, never overwrites.
    assert StorageItem.objects.get(pk=bottle.pk).price == Decimal("12.50")
    assert StorageItem.objects.get(pk=paid.pk).price == Decimal("9.00")

    # Case-insensitive duplicates collapse onto the oldest row.
    assert list(Grape.objects.filter(name__iexact="merlot")) == [
        Grape.objects.get(pk=merlot_a.pk)
    ]
    assert set(Wine.objects.get(pk=wine_b.pk).grapes.values_list("pk", flat=True)) == {
        merlot_a.pk,
        syrah_b.pk,
    }

    # One personal cellar per user, owning their wines and storages.
    cellar_a = Cellar.objects.get(memberships__user_id=alice.pk)
    cellar_b = Cellar.objects.get(memberships__user_id=bob.pk)
    assert cellar_b.currency == "GBP"
    assert cellar_a.currency == "EUR"
    assert CellarMembership.objects.filter(role="owner").count() == 2
    assert set(CellarWine.objects.values_list("cellar_id", "wine_id")) == {
        (cellar_a.pk, wine_a.pk),
        (cellar_b.pk, wine_b.pk),
    }
    assert Storage.objects.get(pk=storage.pk).cellar_id == cellar_a.pk
    assert StorageItemEvent.objects.get(pk=event.pk).cellar_id == cellar_a.pk
    assert StorageItemEvent.objects.get(pk=wine_event.pk).cellar_id == cellar_b.pk
    assert Wine.objects.get(pk=wine_a.pk).created_by_id == alice.pk
