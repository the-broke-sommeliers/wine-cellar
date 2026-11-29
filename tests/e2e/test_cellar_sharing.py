"""Sharing a cellar end to end: invite, join through the link, see the
shared wine and switch the active cellar."""

import pytest
from django.urls import reverse

from wine_cellar.apps.cellar.models import Cellar
from wine_cellar.apps.cellar.services import add_wine_to_cellar

pytestmark = pytest.mark.e2e


@pytest.mark.django_db
def test_invite_join_and_switch(
    live_server, page, login, user_factory, wine_factory, context
):
    alice = user_factory(username="alice")
    bob = user_factory(username="bob")
    wine_factory(user=bob, name="Bob's Private Wine")

    login(alice)
    page.goto(f"{live_server.url}{reverse('cellar-add')}")
    page.locator("#id_name").fill("Our Cellar")
    page.get_by_role("button", name="Save").click()
    page.get_by_role("button", name="Create Invitation").click()
    invite_url = page.locator("td.invite-link").inner_text().strip()
    cellar = Cellar.objects.get(name="Our Cellar")
    add_wine_to_cellar(wine_factory(user=alice, name="Shared Barolo"), cellar, alice)

    context.clear_cookies()
    login(bob)
    page.goto(invite_url)
    page.get_by_role("button", name="Join cellar").click()
    page.wait_for_url(f"**{reverse('cellar-duplicates', kwargs={'pk': cellar.pk})}")

    # Joining makes the shared cellar active.
    page.goto(f"{live_server.url}{reverse('wine-list')}")
    wines = page.locator("ul.wine-card__list").inner_text()
    assert "Shared Barolo" in wines
    assert "Bob's Private Wine" not in wines

    page.locator("#cellar-switcher-select").select_option("all")
    page.get_by_role("button", name="Switch").click()
    page.wait_for_url(f"**{reverse('wine-list')}")
    wines = page.locator("ul.wine-card__list").inner_text()
    assert "Shared Barolo" in wines
    assert "Bob's Private Wine" in wines
