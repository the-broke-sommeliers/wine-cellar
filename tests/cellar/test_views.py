from datetime import timedelta
from http import HTTPStatus

import pytest
from allauth.account.models import EmailAddress
from django.core import mail
from django.test import RequestFactory
from django.urls import reverse
from django.utils import timezone

from wine_cellar.apps.cellar.middleware import SESSION_KEY
from wine_cellar.apps.cellar.models import (
    Cellar,
    CellarInvitation,
    CellarMembership,
    CellarWine,
    InvitationStatus,
    Role,
)
from wine_cellar.apps.cellar.scoping import default_cellar
from wine_cellar.apps.cellar.views import INVITATION_SESSION_KEY
from wine_cellar.apps.storage.models import Storage, StorageItem
from wine_cellar.apps.user.signup_adapter import ConfigurableSignupAccountAdapter
from wine_cellar.apps.wine.models import Size, VintageNote, Wine


@pytest.mark.django_db
def test_create_catalog_only_cellar(client, alice):
    client.force_login(alice)
    r = client.post(reverse("cellar-add"), {"name": "Club", "currency": "USD"})
    cellar = Cellar.objects.get(name="Club")
    assert r.url == reverse("cellar-detail", kwargs={"pk": cellar.pk})
    assert cellar.memberships.get().user == alice
    assert cellar.currency == "USD"
    assert not cellar.storages.exists()


@pytest.mark.django_db
def test_owner_creates_invitation_and_email_is_sent(client, alice, shared):
    client.force_login(alice)
    client.post(
        reverse("cellar-invite", kwargs={"pk": shared.pk}),
        {"email": "carol@example.org"},
    )
    invitation = CellarInvitation.objects.get()
    assert invitation.email == "carol@example.org"
    assert len(mail.outbox) == 1
    assert invitation.token in mail.outbox[0].body
    r = client.get(reverse("cellar-detail", kwargs={"pk": shared.pk}))
    assert invitation.token in r.content.decode()


@pytest.mark.django_db
def test_member_cannot_invite_or_manage(client, bob, alice, shared):
    client.force_login(bob)
    r = client.post(reverse("cellar-invite", kwargs={"pk": shared.pk}), {})
    assert r.status_code == HTTPStatus.FORBIDDEN
    owner = shared.memberships.get(user=alice)
    r = client.post(
        reverse("cellar-member", kwargs={"pk": shared.pk, "membership_pk": owner.pk}),
        {"action": "remove"},
    )
    assert r.status_code == HTTPStatus.FORBIDDEN
    assert not CellarInvitation.objects.exists()


@pytest.mark.django_db
def test_non_member_gets_404(client, user, shared):
    client.force_login(user)
    r = client.get(reverse("cellar-detail", kwargs={"pk": shared.pk}))
    assert r.status_code == HTTPStatus.NOT_FOUND


@pytest.mark.django_db
def test_accepting_invitation_joins_and_activates_cellar(
    client, alice, user_factory, shared
):
    carol = user_factory(username="carol")
    invitation = CellarInvitation.objects.create(cellar=shared, invited_by=alice)
    client.force_login(carol)
    url = reverse("cellar-invitation", kwargs={"token": invitation.token})
    assert client.get(url).status_code == HTTPStatus.OK
    r = client.post(url)
    assert r.url == reverse("cellar-duplicates", kwargs={"pk": shared.pk})
    assert shared.memberships.get(user=carol).role == Role.MEMBER
    invitation.refresh_from_db()
    assert invitation.status == InvitationStatus.ACCEPTED
    assert invitation.accepted_by == carol
    assert client.session[SESSION_KEY] == shared.pk
    # Single use.
    r = client.get(url)
    assert not r.context["usable"]


@pytest.mark.django_db
def test_invitation_restricted_to_verified_email(client, alice, user_factory, shared):
    carol = user_factory(username="carol", email="carol@example.org")
    # Claims the invited address without verifying it.
    mallory = user_factory(username="mallory", email="carol@example.org")
    EmailAddress.objects.create(user=mallory, email="carol@example.org")
    invitation = CellarInvitation.objects.create(
        cellar=shared, invited_by=alice, email="Carol@Example.org"
    )
    url = reverse("cellar-invitation", kwargs={"token": invitation.token})
    client.force_login(mallory)
    r = client.post(url)
    assert r.context["email_mismatch"]
    assert not shared.memberships.filter(user=mallory).exists()

    client.force_login(carol)
    client.post(url)
    assert not shared.memberships.filter(user=carol).exists()
    EmailAddress.objects.create(user=carol, email="carol@example.org", verified=True)
    client.post(url)
    assert shared.memberships.filter(user=carol).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("state", ["expired", "revoked"])
def test_unusable_invitation(client, alice, user_factory, shared, state):
    invitation = CellarInvitation.objects.create(cellar=shared, invited_by=alice)
    if state == "expired":
        invitation.expires_at = timezone.now() - timedelta(minutes=1)
    else:
        invitation.status = InvitationStatus.REVOKED
    invitation.save()
    carol = user_factory()
    client.force_login(carol)
    url = reverse("cellar-invitation", kwargs={"token": invitation.token})
    client.post(url)
    assert not shared.memberships.filter(user=carol).exists()


@pytest.mark.django_db
def test_revoke_invitation(client, alice, shared):
    invitation = CellarInvitation.objects.create(cellar=shared, invited_by=alice)
    client.force_login(alice)
    client.post(reverse("cellar-invitation-revoke", kwargs={"pk": invitation.pk}))
    invitation.refresh_from_db()
    assert invitation.status == InvitationStatus.REVOKED


@pytest.mark.django_db
@pytest.mark.parametrize("enable_signups", [False])
def test_invitation_opens_signup_for_anonymous_visitor(
    client, alice, shared, settings, enable_signups
):
    settings.ENABLE_SIGNUPS = enable_signups
    invitation = CellarInvitation.objects.create(cellar=shared, invited_by=alice)
    adapter = ConfigurableSignupAccountAdapter()
    request = RequestFactory().get("/")
    request.session = {}
    assert not adapter.is_open_for_signup(request)

    r = client.get(reverse("cellar-invitation", kwargs={"token": invitation.token}))
    assert r.status_code == HTTPStatus.OK
    assert client.session[INVITATION_SESSION_KEY] == invitation.token
    request.session = {INVITATION_SESSION_KEY: invitation.token}
    assert adapter.is_open_for_signup(request)

    invitation.status = InvitationStatus.REVOKED
    invitation.save()
    assert not adapter.is_open_for_signup(request)


@pytest.mark.django_db
def test_owner_role_changes(client, alice, bob, shared):
    client.force_login(alice)
    mine = shared.memberships.get(user=alice)
    bobs = shared.memberships.get(user=bob)
    url = reverse("cellar-member", kwargs={"pk": shared.pk, "membership_pk": mine.pk})
    client.post(url, {"action": "make_member"})
    mine.refresh_from_db()
    assert mine.role == Role.OWNER  # the only owner can't step down

    client.post(
        reverse("cellar-member", kwargs={"pk": shared.pk, "membership_pk": bobs.pk}),
        {"action": "make_owner"},
    )
    client.post(url, {"action": "make_member"})
    mine.refresh_from_db()
    bobs.refresh_from_db()
    assert (mine.role, bobs.role) == (Role.MEMBER, Role.OWNER)


@pytest.mark.django_db
def test_owner_removes_member(client, alice, bob, shared):
    client.force_login(alice)
    bobs = shared.memberships.get(user=bob)
    client.post(
        reverse("cellar-member", kwargs={"pk": shared.pk, "membership_pk": bobs.pk}),
        {"action": "remove"},
    )
    assert not shared.memberships.filter(user=bob).exists()


@pytest.mark.django_db
def test_leave_and_cannot_leave_only_cellar(client, alice, bob, shared):
    client.force_login(bob)
    client.post(reverse("cellar-leave", kwargs={"pk": shared.pk}))
    assert not shared.memberships.filter(user=bob).exists()
    personal = default_cellar(bob)
    client.post(reverse("cellar-leave", kwargs={"pk": personal.pk}))
    assert personal.memberships.filter(user=bob).exists()


@pytest.mark.django_db
def test_membership_notification_toggle(client, bob, shared):
    client.force_login(bob)
    client.post(
        reverse("cellar-membership-settings", kwargs={"pk": shared.pk}),
        {"notifications": ""},
    )
    assert not shared.memberships.get(user=bob).notifications


@pytest.mark.django_db
def test_delete_cellar_requires_owner_and_another_cellar(client, alice, bob, shared):
    client.force_login(bob)
    r = client.post(reverse("cellar-delete", kwargs={"pk": shared.pk}))
    assert r.status_code == HTTPStatus.FORBIDDEN
    client.force_login(alice)
    client.post(reverse("cellar-delete", kwargs={"pk": shared.pk}))
    assert not Cellar.objects.filter(pk=shared.pk).exists()
    client.post(reverse("cellar-delete", kwargs={"pk": default_cellar(alice).pk}))
    assert Cellar.objects.filter(pk=default_cellar(alice).pk).exists()


@pytest.mark.django_db
def test_switcher_filters_list_and_ignores_foreign_cellar(
    client, alice, bob, shared, wine_factory, user_factory
):
    personal_wine = wine_factory(user=alice)
    shared_wine = wine_factory(user=alice, cellar=shared)
    client.force_login(alice)

    r = client.get(reverse("wine-list"))
    assert set(r.context["wines"]) == {personal_wine, shared_wine}

    client.post(reverse("cellar-switch"), {"cellar": shared.pk, "next": "/wines/"})
    r = client.get(reverse("wine-list"))
    assert list(r.context["wines"]) == [shared_wine]
    assert r.context["active_cellar"] == shared
    # Detail of a wine outside the active cellar still opens.
    r = client.get(reverse("wine-detail", kwargs={"pk": personal_wine.pk}))
    assert r.status_code == HTTPStatus.OK

    client.post(reverse("cellar-switch"), {"cellar": "all"})
    assert SESSION_KEY not in client.session

    foreign = default_cellar(user_factory())
    r = client.post(reverse("cellar-switch"), {"cellar": foreign.pk})
    assert r.status_code == HTTPStatus.NOT_FOUND


@pytest.mark.django_db
def test_stale_active_cellar_falls_back_to_all(client, bob, shared, wine_factory):
    client.force_login(bob)
    client.post(reverse("cellar-switch"), {"cellar": shared.pk})
    CellarMembership.objects.filter(cellar=shared, user=bob).delete()
    r = client.get(reverse("wine-list"))
    assert r.context["active_cellar"] is None
    assert SESSION_KEY not in client.session


@pytest.mark.django_db
def test_link_wine_into_other_cellar(client, alice, bob, shared, wine_factory):
    wine = wine_factory(user=alice)
    client.force_login(alice)
    r = client.get(reverse("wine-link", kwargs={"pk": wine.pk}))
    assert r.context["candidates"] == [shared]
    client.post(reverse("wine-link", kwargs={"pk": wine.pk}), {"cellar": shared.pk})
    assert set(wine.cellars.all()) == {default_cellar(alice), shared}
    client.force_login(bob)
    r = client.get(reverse("wine-detail", kwargs={"pk": wine.pk}))
    assert r.status_code == HTTPStatus.OK


@pytest.mark.django_db
def test_cannot_link_into_foreign_cellar(client, alice, bob, wine_factory):
    wine = wine_factory(user=alice)
    client.force_login(alice)
    r = client.post(
        reverse("wine-link", kwargs={"pk": wine.pk}),
        {"cellar": default_cellar(bob).pk},
    )
    assert r.status_code == HTTPStatus.NOT_FOUND


def _wine_data(**extra):
    return {
        "name": "Chablis",
        "wine_type": "WH",
        "country": "FR",
        "size": Size.objects.get(name=0.75).pk,
        **extra,
    }


@pytest.mark.django_db
def test_create_into_chosen_cellar(client, alice, shared):
    client.force_login(alice)
    client.post(reverse("wine-add"), _wine_data(cellar=shared.pk))
    wine = Wine.objects.get(name="Chablis")
    assert list(wine.cellars.all()) == [shared]


@pytest.mark.django_db
def test_create_into_foreign_cellar_is_rejected(client, alice, bob):
    client.force_login(alice)
    r = client.post(reverse("wine-add"), _wine_data(cellar=default_cellar(bob).pk))
    assert r.context["form"].errors["cellar"]
    assert not Wine.objects.exists()


@pytest.mark.django_db
def test_duplicate_in_other_cellar_offers_link(client, alice, shared, wine_factory):
    existing = wine_factory(
        user=alice,
        name="Chablis",
        wine_type="WH",
        country="FR",
        size=Size.objects.get(name=0.75),
    )
    client.force_login(alice)
    r = client.post(reverse("wine-add"), _wine_data(name="CHABLIS", cellar=shared.pk))
    errors = " ".join(r.context["form"].non_field_errors())
    link = reverse("wine-link", kwargs={"pk": existing.pk}) + f"?cellar={shared.pk}"
    assert link in errors
    assert Wine.objects.count() == 1


@pytest.mark.django_db
def test_duplicates_view_pairs_and_adds(client, alice, bob, shared, wine_factory):
    size = Size.objects.get(name=0.75)
    mine = wine_factory(user=bob, name="Rioja", wine_type="RE", country="ES", size=size)
    theirs = wine_factory(
        user=alice, cellar=shared, name="rioja", wine_type="RE", country="ES", size=size
    )
    other = wine_factory(user=bob, name="Soave")
    client.force_login(bob)
    url = reverse("cellar-duplicates", kwargs={"pk": shared.pk})
    r = client.get(url)
    assert r.context["pairs"] == [(mine, theirs)]
    assert r.context["unmatched"] == [other]
    client.post(url, {"wines": [other.pk]})
    assert shared in other.cellars.all()


@pytest.mark.django_db
def test_merge_folds_duplicate_into_keeper(
    client,
    alice,
    bob,
    shared,
    wine_factory,
    vintage_factory,
    storage_item_factory,
    vintage_note_factory,
    grape_factory,
):
    keeper = wine_factory(user=alice, cellar=shared, _create_default_vintage=False)
    dup = wine_factory(
        user=alice,
        name="Typo",
        grapes=[grape_factory(name="Syrah")],
        _create_default_vintage=False,
    )
    k2019 = vintage_factory(wine=keeper, year=2019)
    d2019 = vintage_factory(wine=dup, year=2019, abv=13.5)
    d2020 = vintage_factory(wine=dup, year=2020)
    newer = vintage_note_factory(vintage=k2019, user=alice, rating=7, comment="new")
    older = vintage_note_factory(vintage=d2019, user=alice, rating=5, comment="old")
    VintageNote.objects.filter(pk=older.pk).update(
        modified=newer.modified - timedelta(days=1)
    )
    vintage_note_factory(vintage=d2019, user=bob, rating=4)
    personal_storage = Storage.objects.get(cellar=default_cellar(alice))
    bottle = storage_item_factory(storage=personal_storage, vintage=d2019)

    client.force_login(alice)
    url = reverse("wine-merge") + f"?wines={keeper.pk}&wines={dup.pk}"
    r = client.get(url)
    assert r.context["allowed"]
    r = client.post(
        reverse("wine-merge"),
        {"wines": [keeper.pk, dup.pk], "keep": keeper.pk, "field_name": dup.pk},
    )
    assert r.url == reverse("wine-detail", kwargs={"pk": keeper.pk})

    keeper.refresh_from_db()
    assert keeper.name == "Typo"
    assert not Wine.objects.filter(pk=dup.pk).exists()
    assert set(keeper.cellars.all()) == {shared, default_cellar(alice)}
    assert set(keeper.vintages.values_list("year", flat=True)) == {2019, 2020}
    assert keeper.vintages.get(pk=d2020.pk)
    k2019.refresh_from_db()
    assert k2019.abv == 12.0  # keeper's value wins when set
    assert StorageItem.objects.get(pk=bottle.pk).vintage == k2019
    alices = VintageNote.objects.get(vintage=k2019, user=alice)
    assert alices.rating == 7
    assert alices.comment == "new\n\nold"
    assert VintageNote.objects.get(vintage=k2019, user=bob).rating == 4
    assert keeper.grapes.filter(name="Syrah").exists()


@pytest.mark.django_db
def test_merge_forbidden_across_foreign_cellar(
    client, alice, bob, user_factory, wine_factory
):
    carol = user_factory()
    mine = wine_factory(user=alice)
    other = wine_factory(user=carol)
    CellarWine.objects.create(cellar=default_cellar(alice), wine=other)
    client.force_login(alice)
    r = client.get(reverse("wine-merge") + f"?wines={mine.pk}&wines={other.pk}")
    assert not r.context["allowed"]
    r = client.post(
        reverse("wine-merge"), {"wines": [mine.pk, other.pk], "keep": mine.pk}
    )
    assert r.status_code == HTTPStatus.FORBIDDEN
    assert Wine.objects.filter(pk=other.pk).exists()


@pytest.mark.django_db
def test_merge_choose_suggests_duplicates(client, alice, wine_factory):
    size = Size.objects.get(name=0.75)
    wine = wine_factory(user=alice, name="Fino", wine_type="FO", size=size)
    twin = wine_factory(user=alice, name="FINO", wine_type="FO", size=size)
    wine_factory(user=alice, name="Other")
    client.force_login(alice)
    r = client.get(reverse("wine-merge-choose", kwargs={"pk": wine.pk}))
    assert list(r.context["suggestions"]) == [twin]
