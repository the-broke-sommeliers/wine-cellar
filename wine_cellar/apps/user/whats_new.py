import dataclasses

from django.core.cache import caches
from django.utils.translation import gettext_lazy as _

whats_new_cache = caches["whats_new"]
WHATS_NEW_CACHE_TIMEOUT = 60 * 60  # seconds; safety-net TTL for out-of-band DB writes


def whats_new_cache_key(user_id):
    return f"whats_new_last_seen_{user_id}"


@dataclasses.dataclass(frozen=True)
class WhatsNewRelease:
    version: str
    items: list


# Newest first. Append-only: never remove/reorder past entries - a user's
# stored last_seen_whats_new_version must always still be found in this list,
# otherwise get_unseen_releases() falls through and re-shows everything.
# Not every release needs an entry, only ones with user-facing highlights.
WHATS_NEW_RELEASES = [
    WhatsNewRelease(
        version="0.16.1",
        items=[
            _("Wine Cellar is now available in Dutch."),
        ],
    ),
    WhatsNewRelease(
        version="0.16.0",
        items=[
            _(
                "You can now add a wine from a photo of a menu or wine list."
                " Optionally tell the AI which wine you mean."
            ),
            _(
                "The wine list now makes better use of wide screens. Under"
                " Settings you can choose how many wines are shown per row,"
                " or keep the list compact."
            ),
            _(
                "Filters on the wine list now apply as soon as you change"
                " them, no need to press the filter button anymore."
            ),
            _(
                "Vintages now have their own tasting notes field, and the"
                " comment is no longer limited to 250 characters."
            ),
            _(
                "The wine's detail page has an AI tasting notes box for each"
                " vintage and a food pairings box for the wine. If AI is set"
                " up, Generate fills them in for you. You can also edit them"
                " or paste in notes from any AI tool you like."
            ),
        ],
    ),
    WhatsNewRelease(
        version="0.15.0",
        items=[
            _(
                "Adding a wine via AI now checks if you already have it. If a"
                " match is found, you can add it as a new vintage of that wine"
                " instead of accidentally creating a duplicate."
            ),
        ],
    ),
    WhatsNewRelease(
        version="0.14.0",
        items=[
            _(
                "As it's now the season, Federweisser and Federroter are"
                " now available as wine types."
            ),
        ],
    ),
    WhatsNewRelease(
        version="0.13.0",
        items=[
            _(
                "A wine can now have several vintages, so you no longer need "
                "a separate entry for every year. Your existing wines were "
                "automatically merged to fit the new setup. Let us know what "
                "you think of the new design."
            ),
            _('Added a "What\'s New" screen to highlight notable changes.'),
            _(
                "The map view can now be filtered just like the wine list, "
                "and out-of-stock wines are shown with a distinct marker "
                "color."
            ),
        ],
    ),
]


def get_unseen_releases(last_seen_version):
    known_versions = {release.version for release in WHATS_NEW_RELEASES}
    if last_seen_version and last_seen_version not in known_versions:
        # Unrecognized version (e.g. a past release entry was later removed,
        # violating the append-only convention). Fail safe: don't resurface
        # every release, just show nothing new.
        return []

    unseen = []
    for release in WHATS_NEW_RELEASES:
        if release.version == last_seen_version:
            break
        unseen.append(release)
    return unseen


def get_latest_whats_new_version():
    return WHATS_NEW_RELEASES[0].version if WHATS_NEW_RELEASES else ""
