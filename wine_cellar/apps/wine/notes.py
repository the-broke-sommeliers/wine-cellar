"""Per-user notes (rating, comment, tasting notes) on shared vintages."""

from collections import defaultdict

from wine_cellar.apps.cellar.scoping import visible_notes
from wine_cellar.apps.wine.models import VintageNote

NOTE_FIELDS = VintageNote.FIELDS


class RatingSummary:
    def __init__(self, notes, user):
        self.ratings = [n for n in notes if n.rating is not None]
        self.user = user

    @property
    def count(self):
        return len(self.ratings)

    @property
    def average(self):
        if not self.ratings:
            return None
        return sum(n.rating for n in self.ratings) / len(self.ratings)

    @property
    def average_display(self):
        avg = self.average
        return None if avg is None else f"{avg:.1f}".rstrip("0").rstrip(".")

    @property
    def shows_average(self):
        """Hide the average when only the viewer rated."""
        return any(n.user_id != self.user.pk for n in self.ratings)


def attach_notes(user, vintages):
    """Set ``my_note``, ``other_notes`` and ``ratings`` on each vintage and
    return the list."""
    vintages = list(vintages)
    by_vintage = defaultdict(list)
    notes = (
        visible_notes(user)
        .filter(vintage__in=vintages)
        .select_related("user")
        .order_by("user__username")
    )
    for note in notes:
        by_vintage[note.vintage_id].append(note)
    for vintage in vintages:
        notes = by_vintage[vintage.pk]
        vintage.my_note = next((n for n in notes if n.user_id == user.pk), None)
        vintage.other_notes = [
            n for n in notes if n.user_id != user.pk and not n.is_empty
        ]
        vintage.ratings = RatingSummary(notes, user)
    return vintages


def wine_ratings(user, vintages):
    """Rating summary over every visible note on all of a wine's vintages
    (needs ``attach_notes`` first)."""
    notes = []
    for vintage in vintages:
        if vintage.my_note:
            notes.append(vintage.my_note)
        notes.extend(vintage.other_notes)
    return RatingSummary(notes, user)


def note_initial(vintage, user):
    note = VintageNote.objects.filter(vintage=vintage, user=user).first()
    return {field: getattr(note, field) for field in NOTE_FIELDS} if note else {}


def save_note(vintage, user, cleaned_data):
    values = {field: cleaned_data.get(field) for field in NOTE_FIELDS}
    values["comment"] = values["comment"] or ""
    values["tasting_notes"] = values["tasting_notes"] or ""
    if (
        values["rating"] is None
        and not values["comment"]
        and not values["tasting_notes"]
    ):
        VintageNote.objects.filter(vintage=vintage, user=user).delete()
        return None
    note, _ = VintageNote.objects.update_or_create(
        vintage=vintage, user=user, defaults=values
    )
    return note
