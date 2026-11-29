import pytest

from wine_cellar.apps.cellar.models import CellarMembership, Role
from wine_cellar.apps.cellar.scoping import default_cellar, forget_cellar_ids
from wine_cellar.apps.cellar.services import create_cellar


@pytest.fixture
def alice(user_factory):
    return user_factory(username="alice")


@pytest.fixture
def bob(user_factory):
    return user_factory(username="bob")


@pytest.fixture
def shared(alice, bob):
    """A catalog-only cellar owned by alice with bob as member."""
    cellar = create_cellar(alice, "Shared", with_storage=False)
    CellarMembership.objects.create(cellar=cellar, user=bob, role=Role.MEMBER)
    forget_cellar_ids(alice)
    forget_cellar_ids(bob)
    return cellar


@pytest.fixture
def personal():
    return default_cellar
