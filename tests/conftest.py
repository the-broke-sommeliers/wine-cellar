import json
import shutil
from pathlib import Path

import pytest
from django.conf import settings
from django.core.cache import caches
from pytest_factoryboy import register

from wine_cellar.apps.storage.tests.factories import (
    StorageFactory,
    StorageItemEventFactory,
    StorageItemFactory,
    StorageLabelFactory,
)
from wine_cellar.apps.user.tests.factories import UserFactory, UserSettingsFactory
from wine_cellar.apps.wine.tests.factories import (
    AppellationFactory,
    AttributeFactory,
    FoodPairingFactory,
    GrapeFactory,
    RegionFactory,
    SizeFactory,
    SourceFactory,
    VineyardFactory,
    VintageFactory,
    VintageNoteFactory,
    WineFactory,
    WineImageFactory,
)

register(UserFactory)
register(UserSettingsFactory)
register(WineFactory)
register(VintageFactory)
register(VintageNoteFactory)
register(GrapeFactory)
register(WineImageFactory)
register(VineyardFactory)
register(FoodPairingFactory)
register(AttributeFactory)
register(SizeFactory)
register(SourceFactory)
register(StorageFactory)
register(StorageItemFactory)
register(StorageItemEventFactory)
register(StorageLabelFactory)
register(RegionFactory)
register(AppellationFactory)


@pytest.fixture(autouse=True)
def _clear_whats_new_cache():
    caches["whats_new"].clear()
    yield
    caches["whats_new"].clear()


@pytest.fixture
def clear_image_folder():
    yield
    path = settings.BASE_DIR / Path("test_media")
    if path.exists():
        shutil.rmtree(path)


@pytest.fixture
def geojson_point():
    return json.dumps(
        {"type": "Feature", "geometry": {"type": "Point", "coordinates": [90.0, 45.0]}}
    )


@pytest.fixture
def geojson_point_dict():
    return {
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [90.0, 45.0]},
    }
