from datetime import timedelta

import pytest
from django.core import mail
from django.utils import timezone

from wine_cellar.apps.cellar.scoping import default_cellar
from wine_cellar.apps.storage.models import Storage
from wine_cellar.apps.wine.fields import get_or_create_vocab
from wine_cellar.apps.wine.models import Grape
from wine_cellar.apps.wine.tasks import drink_by_reminder, opened_bottle_reminder


@pytest.mark.django_db
def test_drink_by_reminder_fans_out_to_members(
    alice,
    bob,
    shared,
    wine_factory,
    vintage_factory,
    storage_factory,
    storage_item_factory,
):
    date = timezone.localdate() + timedelta(days=14)
    wine = wine_factory(user=alice, cellar=shared, _create_default_vintage=False)
    vintage = vintage_factory(wine=wine, drink_by=date)
    storage = storage_factory(user=alice, cellar=shared, rows=0, columns=0)
    storage_item_factory(storage=storage, vintage=vintage)
    drink_by_reminder()
    assert sorted(m.to[0] for m in mail.outbox) == sorted([alice.email, bob.email])


@pytest.mark.django_db
def test_reminders_respect_membership_opt_out(
    alice, bob, shared, wine_factory, storage_factory, storage_item_factory
):
    shared.memberships.filter(user=bob).update(notifications=False)
    wine = wine_factory(user=alice, cellar=shared)
    storage = storage_factory(user=alice, cellar=shared, rows=0, columns=0)
    storage_item_factory(
        storage=storage,
        vintage=wine.latest_vintage,
        opened=True,
        drink_by=timezone.localdate(),
    )
    opened_bottle_reminder()
    assert [m.to[0] for m in mail.outbox] == [alice.email]


@pytest.mark.django_db
def test_one_email_per_user_across_cellars(
    alice, shared, wine_factory, vintage_factory, storage_item_factory
):
    date = timezone.localdate() + timedelta(days=14)
    wine = wine_factory(user=alice, cellar=shared, _create_default_vintage=False)
    vintage = vintage_factory(wine=wine, drink_by=date)
    storage = Storage.objects.get(cellar=default_cellar(alice))
    storage_item_factory(storage=storage, vintage=vintage)
    drink_by_reminder()
    assert len(mail.outbox) == 1


@pytest.mark.django_db
def test_partners_bottles_do_not_remind_others(
    alice, bob, shared, wine_factory, vintage_factory, storage_item_factory
):
    date = timezone.localdate() + timedelta(days=14)
    wine = wine_factory(user=alice, cellar=shared, _create_default_vintage=False)
    vintage = vintage_factory(wine=wine, drink_by=date)
    storage_item_factory(
        storage=Storage.objects.get(cellar=default_cellar(bob)), vintage=vintage
    )
    drink_by_reminder()
    assert [m.to[0] for m in mail.outbox] == [bob.email]


@pytest.mark.django_db
def test_vocab_is_shared_case_insensitively(alice, bob):
    grape = get_or_create_vocab(Grape, "name", "Pinot Noir", alice)
    assert get_or_create_vocab(Grape, "name", "pinot noir", bob) == grape
    assert Grape.objects.filter(name__iexact="pinot noir").count() == 1


@pytest.mark.django_db
def test_mcp_tools_are_scoped_to_users_cellars(
    monkeypatch,
    alice,
    bob,
    shared,
    wine_factory,
    storage_factory,
    storage_item_factory,
):
    from mcp_server import server

    mine = wine_factory(user=alice, name="Alice Riesling")
    ours = wine_factory(user=bob, cellar=shared, name="Shared Riesling")
    wine_factory(user=bob, name="Bob Riesling")
    storage_item_factory(
        storage=Storage.objects.get(cellar=default_cellar(bob)),
        vintage=ours.latest_vintage,
    )
    storage_item_factory(
        storage=Storage.objects.get(cellar=default_cellar(alice)),
        vintage=mine.latest_vintage,
    )
    monkeypatch.setenv("WINE_CELLAR_MCP_USER", alice.username)
    result = server.check_stock("Riesling")
    assert "Alice Riesling: 1 bottle(s)" in result
    assert "Shared Riesling: 0 bottle(s)" in result
    assert "Bob Riesling" not in result
