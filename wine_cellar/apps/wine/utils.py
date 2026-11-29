from __future__ import annotations

import logging
import os
from typing import TYPE_CHECKING

from django.conf import settings
from django.core.cache import caches
from PIL import ExifTags, Image

if TYPE_CHECKING:
    from wine_cellar.apps.wine.models import Wine

logger = logging.getLogger(__name__)

_DASH_CHARS = "‐‑‒–—―−"  # hyphen..horizontal bar, minus sign
_DASH_TRANSLATION = str.maketrans({c: "-" for c in _DASH_CHARS})

wine_prefill_cache = caches["wine_prefill"]
WINE_PREFILL_TIMEOUT = 6 * 60 * 60  # seconds


def ai_enabled():
    return bool(
        getattr(settings, "AI_MODEL", None) and getattr(settings, "AI_API_KEY", None)
    )


def ai_tasting_notes_cache_key(vintage_id):
    return f"ai_tasting_notes_{vintage_id}"


def ai_food_pairings_cache_key(wine_id):
    return f"ai_food_pairings_{wine_id}"


def user_directory_path(instance, filename):
    # Referenced by old migrations only.
    return "user_{0}/{1}".format(instance.user.pk, filename)


def wine_directory_path(instance, filename):
    return "wines/{0}/{1}".format(instance.vintage.wine_id, filename)


def make_thumbnail(instance, height=225):
    """
    Creates a proportional thumbnail with given height.
    Returns the path to the thumbnail file.
    """
    image_path = instance.image.name
    full_path = os.path.join(settings.MEDIA_ROOT, image_path)
    img = Image.open(full_path)

    # Formats with no _getexif() at all (PNG, BMP, ...) are a routine,
    # expected case - only warn when the format claims EXIF support but
    # reading it still fails (corrupt/malformed data).
    get_exif = getattr(img, "_getexif", None)
    if callable(get_exif):
        try:
            for orientation in ExifTags.TAGS.keys():
                if ExifTags.TAGS[orientation] == "Orientation":
                    break
            exif = get_exif()
            if exif:
                orientation_value = exif.get(orientation)
                if orientation_value == 3:
                    img = img.rotate(180, expand=True)
                elif orientation_value == 6:
                    img = img.rotate(270, expand=True)
                elif orientation_value == 8:
                    img = img.rotate(90, expand=True)
        except Exception:
            logger.warning(
                "Failed to read EXIF orientation while creating thumbnail for %s",
                image_path,
                exc_info=True,
            )

    aspect = img.width / img.height
    width = int(height * aspect)

    img.thumbnail((width, height), Image.LANCZOS)
    base, ext = os.path.splitext(image_path)
    name = f"{base}_thumb{ext}"
    thumb_full_path = os.path.join(settings.MEDIA_ROOT, name)

    img.save(thumb_full_path, format=img.format, quality=100)
    return name


def wine_to_json(wine: Wine) -> dict:
    if not wine:
        return None
    feature = {
        "name": wine.name,
        "country": wine.country,
        "country_name": wine.country_name,
        "country_icon": wine.country_icon,
        "image": wine.image_thumbnail,
        "vintage": wine.vintage_years_display,
        "location": wine.location,
        "url": wine.get_absolute_url(),
        "total_stock": wine.total_stock,
    }
    return feature


def get_map_attributes(
    wines: list[Wine] = None,
    point: str = None,
    height: str = "",
    data_url: str = None,
) -> dict:
    map_settings = {
        "attribution": '<a href="https://openfreemap.org" target="_blank">'
        + 'OpenFreeMap</a> <a href="https://www.openmaptiles.org/" '
        + 'target="_blank">© OpenMapTiles</a> Data from '
        + '<a href="https://www.openstreetmap.org/copyright" '
        + 'target="_blank">OpenStreetMap</a>',
        "baseUrl": settings.MAP_BASEURL,
    }
    if point:
        map_settings["point"] = point
    if height:
        map_settings["style"] = {"height": height}
    if data_url:
        map_settings["dataUrl"] = data_url

    attributes = {"map": map_settings}
    if wines is not None:
        wines = [wine_to_json(w) for w in wines]
        attributes["wines"] = wines
    return attributes


def match_choice_label(value, choices):
    """Case-insensitive match of `value` against a Django choices list's
    labels. Returns the matching value, or None if nothing matches."""
    value = (value or "").strip().lower()
    for val, label in choices:
        if label.lower() == value:
            return val
    return None


def lat_long_to_geojson(lat_long: str) -> dict:
    lat_str, long_str = lat_long.translate(_DASH_TRANSLATION).split(",")
    lat = float(lat_str.strip())
    long = float(long_str.strip())

    if not (-90 <= lat <= 90) or not (-180 <= long <= 180):
        raise ValueError(f"Coordinates out of range: lat={lat}, long={long}")

    return {
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [long, lat]},
    }
