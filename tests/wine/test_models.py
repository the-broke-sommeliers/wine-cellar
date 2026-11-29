import datetime
from pathlib import Path

import pytest
from django.conf import settings
from django.db.models.signals import post_save
from django.templatetags.static import static

from wine_cellar.apps.storage.models import Storage
from wine_cellar.apps.wine.models import ImageType, WineImage
from wine_cellar.apps.wine.signals import generate_thumbnail


@pytest.mark.django_db
def test_wine_model(user, wine_factory, grape_factory, django_assert_num_queries):
    grape = grape_factory(name="Merlot")
    wine = wine_factory(user=user, grapes=[grape])
    with django_assert_num_queries(1):
        assert wine.get_grapes == grape.name
    # 1 query for latest_vintage, 1 for that vintage's image lookup.
    with django_assert_num_queries(2):
        assert wine.image == static("images/bottle.svg")


@pytest.mark.django_db
def test_wine_image_thumbnail_falls_back_to_full_image_when_no_thumbnail(
    clear_image_folder,
    user,
    wine_factory,
    wine_image_factory,
    django_assert_num_queries,
):
    """`generate_thumbnail` normally fills `thumbnail` on every save - to
    observe the pre-signal/signal-skipped fallback, create the front image
    with the signal disconnected."""
    wine = wine_factory(user=user)
    vintage = wine.latest_vintage
    post_save.disconnect(generate_thumbnail, sender=WineImage)
    try:
        front = wine_image_factory(
            user=user, vintage=vintage, image_type=ImageType.FRONT
        )
    finally:
        post_save.connect(generate_thumbnail, sender=WineImage)
    assert not front.thumbnail
    # latest_vintage is already cached from the fetch above - only the
    # vintage's own image lookup remains.
    with django_assert_num_queries(1):
        assert wine.image_thumbnail == front.image.url


@pytest.mark.django_db
def test_wine_image_thumbnails_returns_ordered_by_type(
    clear_image_folder,
    user,
    wine_factory,
    wine_image_factory,
    django_assert_num_queries,
):
    wine = wine_factory(user=user)
    vintage = wine.latest_vintage
    # Created out of order, and skipping LABEL_FRONT entirely.
    label_back = wine_image_factory(
        user=user, vintage=vintage, image_type=ImageType.LABEL_BACK
    )
    front = wine_image_factory(user=user, vintage=vintage, image_type=ImageType.FRONT)
    back = wine_image_factory(user=user, vintage=vintage, image_type=ImageType.BACK)
    front.refresh_from_db()
    back.refresh_from_db()
    label_back.refresh_from_db()
    # latest_vintage is already cached from the fetch above - only the
    # vintage's own image lookup remains.
    with django_assert_num_queries(1):
        assert wine.image_thumbnails == [
            front.thumbnail.url,
            back.thumbnail.url,
            label_back.thumbnail.url,
        ]


@pytest.mark.django_db
def test_vineyard_model(vineyard):
    assert vineyard.name == str(vineyard)


@pytest.mark.django_db
def test_food_pairing_model(food_pairing):
    assert food_pairing.name == str(food_pairing)


@pytest.mark.django_db
def test_attribute_model(attribute):
    assert attribute.name == str(attribute)


@pytest.mark.django_db
def test_wine_image(
    clear_image_folder,
    user,
    wine_factory,
    wine_image_factory,
    django_assert_num_queries,
):
    wine = wine_factory(user=user)
    vintage = wine.latest_vintage
    wine_image = wine_image_factory(user=user, vintage=vintage)
    # latest_vintage is already cached from the fetch above - only the
    # vintage's own image lookup remains.
    with django_assert_num_queries(1):
        assert wine.image == wine_image.image.url
    assert wine_image.image.path == str(
        settings.MEDIA_ROOT / Path(f"wines/{wine.pk}/example.jpg")
    )


# ---------------------------------------------------------------------------
# Wine model property coverage
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_get_type_label(user, wine_factory):
    wine = wine_factory(user=user, wine_type="RE")
    assert wine.get_type == "Red"


@pytest.mark.django_db
def test_get_type_label_federweisser(user, wine_factory):
    wine = wine_factory(user=user, wine_type="FW")
    assert wine.get_type == "Federweisser"


@pytest.mark.django_db
def test_get_type_label_federroter(user, wine_factory):
    wine = wine_factory(user=user, wine_type="FR")
    assert wine.get_type == "Federroter"


@pytest.mark.django_db
def test_get_category_label(user, wine_factory):
    wine = wine_factory(user=user, wine_type="WH")
    wine.category = "DR"
    wine.save()
    assert wine.get_category == "Dry"


@pytest.mark.django_db
def test_get_category_none(user, wine_factory):
    wine = wine_factory(user=user)
    wine.category = None
    wine.save()
    assert wine.get_category is None


@pytest.mark.django_db
def test_country_name(user, wine_factory):
    wine = wine_factory(user=user, country="DE")
    assert wine.country_name == "Germany"


@pytest.mark.django_db
def test_country_icon(user, wine_factory):
    wine = wine_factory(user=user, country="DE")
    assert wine.country_icon  # flag emoji, non-empty


@pytest.mark.django_db
def test_total_stock_excludes_deleted(user, wine_factory, storage_item_factory):
    wine = wine_factory(user=user)
    vintage = wine.latest_vintage
    storage = Storage.objects.filter(created_by=user).first()
    storage_item_factory(vintage=vintage, storage=storage)
    storage_item_factory(vintage=vintage, storage=storage, deleted=True)
    assert wine.total_stock == 1


@pytest.mark.django_db
def test_get_food_pairings(user, wine_factory, food_pairing_factory):
    pairing1 = food_pairing_factory(name="Cheese")
    pairing2 = food_pairing_factory(name="Steak")
    wine = wine_factory(user=user)
    wine.food_pairings.set([pairing1, pairing2])
    result = wine.get_food_pairings
    assert "Cheese" in result
    assert "Steak" in result


@pytest.mark.django_db
def test_get_attributes(user, wine_factory, attribute_factory):
    attr1 = attribute_factory(name="Organic")
    attr2 = attribute_factory(name="Natural")
    wine = wine_factory(user=user)
    wine.attributes.set([attr1, attr2])
    result = wine.get_attributes
    assert "Organic" in result
    assert "Natural" in result


@pytest.mark.django_db
def test_get_vineyards(user, wine_factory, vineyard_factory):
    v1 = vineyard_factory(name="Estate A")
    v2 = vineyard_factory(name="Estate B")
    wine = wine_factory(user=user)
    wine.vineyard.set([v1, v2])
    result = wine.get_vineyards
    assert "Estate A" in result
    assert "Estate B" in result


@pytest.mark.django_db
def test_get_sources(user, wine_factory, source_factory):
    s1 = source_factory(name="Supermarket")
    s2 = source_factory(name="Winery Direct")
    wine = wine_factory(user=user)
    wine.source.set([s1, s2])
    result = wine.get_sources
    assert "Supermarket" in result
    assert "Winery Direct" in result


@pytest.mark.django_db
def test_drink_by_warning_date(user, vintage_factory):
    vintage = vintage_factory(wine__user=user)
    expected = datetime.date.today() + datetime.timedelta(days=30)
    assert vintage.drink_by_warning_date == expected


@pytest.mark.django_db
def test_grape_str_empty_name(grape_factory):
    grape = grape_factory(name="")
    assert str(grape) == ""


@pytest.mark.django_db
def test_wine_get_abv_range_single_value(user, wine_factory, vintage_factory):
    wine = wine_factory(user=user, _create_default_vintage=False)
    vintage_factory(wine=wine, abv=13.0)
    assert wine.get_abv_range == "13.0%"


@pytest.mark.django_db
def test_wine_get_abv_range_spans_vintages(user, wine_factory, vintage_factory):
    wine = wine_factory(user=user, _create_default_vintage=False)
    vintage_factory(wine=wine, abv=13.0)
    vintage_factory(wine=wine, abv=14.5)
    assert wine.get_abv_range == "13.0–14.5%"


@pytest.mark.django_db
def test_wine_get_abv_range_none_when_unset(user, wine_factory, vintage_factory):
    wine = wine_factory(user=user, _create_default_vintage=False)
    vintage_factory(wine=wine, abv=None)
    assert wine.get_abv_range is None
