from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

from wine_cellar.apps.cellar.models import Cellar
from wine_cellar.apps.wine.models import TimestampedModel, Vintage, Wine


class StorageLabelAxis(models.TextChoices):
    ROW = "row", _("Row")
    COLUMN = "column", _("Column")


class Storage(TimestampedModel):
    cellar = models.ForeignKey(
        Cellar, on_delete=models.CASCADE, related_name="storages"
    )
    name = models.CharField(max_length=100, verbose_name="Storage Name")
    description = models.TextField(
        verbose_name="Storage Description", null=True, blank=True
    )
    location = models.CharField(max_length=100, verbose_name="Location")
    rows = models.PositiveIntegerField(default=0, verbose_name="Number of Rows")
    columns = models.PositiveIntegerField(default=0, verbose_name="Number of Columns")
    swap_axes = models.BooleanField(default=False, verbose_name="Show Columns First")
    row_labels_enabled = models.BooleanField(
        default=True, verbose_name="Show Row Labels"
    )
    column_labels_enabled = models.BooleanField(
        default=True, verbose_name="Show Column Labels"
    )

    def __str__(self):
        return self.name

    @property
    def total_slots(self):
        return self.rows * self.columns

    @property
    def used_slots(self):
        return self.items.filter(deleted=False).count()

    @property
    def is_full(self):
        return self.used_slots >= self.total_slots

    @property
    def is_unlimited(self):
        return self.rows == 0 or self.columns == 0

    def is_slot_occupied(self, row, column):
        return self.items.filter(row=row, column=column, deleted=False).exists()

    def sort_key(self, row, column):
        return (column or 0, row or 0) if self.swap_axes else (row or 0, column or 0)

    def grid_cells(self, exclude_item=None):
        """All cells of a gridded storage, tagged occupied/free/current.
        Empty list for unlimited storages."""
        if self.is_unlimited:
            return []
        # Prefer the Prefetch cache populated by storage_picker_payload() for
        # the multi-storage picker over a fresh per-storage query.
        prefetched = getattr(self, "_prefetched_grid_items", None)
        if prefetched is not None:
            items = prefetched
            if exclude_item is not None:
                items = [item for item in items if item.pk != exclude_item.pk]
            used = {(item.row, item.column) for item in items}
        else:
            items = self.items.filter(deleted=False, row__isnull=False)
            if exclude_item is not None:
                items = items.exclude(pk=exclude_item.pk)
            used = set(items.values_list("row", "column"))
        current = None
        if (
            exclude_item is not None
            and exclude_item.storage_id == self.pk
            and exclude_item.row
            and exclude_item.column
        ):
            current = (exclude_item.row, exclude_item.column)
        cells = []
        for row in range(1, self.rows + 1):
            for column in range(1, self.columns + 1):
                if (row, column) == current:
                    state = "current"
                elif (row, column) in used:
                    state = "occupied"
                else:
                    state = "free"
                cells.append({"row": row, "column": column, "state": state})
        cells.sort(key=lambda cell: self.sort_key(cell["row"], cell["column"]))
        return cells

    def free_slots(self, exclude_item=None):
        """(row, column) pairs a caller may validly select."""
        return [
            (cell["row"], cell["column"])
            for cell in self.grid_cells(exclude_item)
            if cell["state"] != "occupied"
        ]

    @property
    def get_wines(self):
        return (
            self.items.filter(deleted=False)
            .select_related("vintage__wine")
            .order_by("row", "column")
        )

    def _labels(self, axis):
        prefetched = getattr(self, "_prefetched_labels", None)
        if prefetched is not None:
            return {
                label.index: label.name for label in prefetched if label.axis == axis
            }
        return {label.index: label.name for label in self.labels.filter(axis=axis)}

    @property
    def row_labels(self):
        return self._labels(StorageLabelAxis.ROW)

    @property
    def column_labels(self):
        return self._labels(StorageLabelAxis.COLUMN)


class StorageItem(TimestampedModel):
    storage = models.ForeignKey(Storage, on_delete=models.CASCADE, related_name="items")
    vintage = models.ForeignKey(Vintage, on_delete=models.CASCADE)
    row = models.PositiveIntegerField(null=True, blank=True)
    column = models.PositiveIntegerField(null=True, blank=True)
    deleted = models.BooleanField(default=False)
    price = models.DecimalField(max_digits=6, decimal_places=2, null=True)
    opened = models.BooleanField(default=False)
    opened_note = models.TextField(blank=True, null=True)
    drink_by = models.DateField(blank=True, null=True)

    class Meta:
        constraints = [
            # Backstop for the locking in the storage views - immediate, not
            # deferred, since writers must vacate (row=column=None) before
            # reusing a cell anyway (see _shift_toward).
            models.UniqueConstraint(
                fields=["storage", "row", "column"],
                condition=Q(deleted=False, row__isnull=False, column__isnull=False),
                name="unique_active_slot_per_storage",
            )
        ]


class StorageItemEventType(models.TextChoices):
    ADDED = "added", _("Added")
    OPENED = "opened", _("Opened")
    CONSUMED = "consumed", _("Consumed")
    REMOVED = "removed", _("Removed")
    UNDO_OPEN = "undo_open", _("Opening Undone")
    WINE_ADDED = "wine_added", _("Wine Added")
    WINE_REMOVED = "wine_removed", _("Wine Removed")
    VINTAGE_REMOVED = "vintage_removed", _("Vintage Removed")


class StorageItemEvent(TimestampedModel):
    """Immutable per-action history row. `wine_name` is snapshotted so the
    trail survives a hard-deleted wine/bottle."""

    cellar = models.ForeignKey(
        Cellar, on_delete=models.CASCADE, null=True, related_name="events"
    )
    storage_item = models.ForeignKey(
        StorageItem,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="events",
    )
    wine = models.ForeignKey(
        Wine, on_delete=models.SET_NULL, null=True, blank=True, related_name="events"
    )
    wine_name = models.CharField(max_length=100)
    vintage = models.ForeignKey(
        Vintage,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="events",
    )
    vintage_year = models.PositiveIntegerField(null=True, blank=True)
    event_type = models.CharField(max_length=16, choices=StorageItemEventType.choices)
    note = models.TextField(blank=True, null=True)

    # Icon per event type - unmapped types fall back to _DEFAULT_ICON.
    _EVENT_ICONS = {
        StorageItemEventType.ADDED: "fa-regular fa-plus",
        StorageItemEventType.OPENED: "fa-solid fa-bottle-droplet",
        StorageItemEventType.CONSUMED: "fa-solid fa-wine-glass-empty",
        StorageItemEventType.REMOVED: "fa-regular fa-trash-can",
        StorageItemEventType.UNDO_OPEN: "fa-solid fa-rotate-left",
        StorageItemEventType.WINE_ADDED: "fa-regular fa-plus",
        StorageItemEventType.WINE_REMOVED: "fa-regular fa-trash-can",
        StorageItemEventType.VINTAGE_REMOVED: "fa-regular fa-trash-can",
    }
    _DEFAULT_ICON = "fa-solid fa-circle-info"

    class Meta:
        ordering = ("-created",)

    def __str__(self):
        return f"{self.wine_name} {self.event_type} @ {self.created:%Y-%m-%d}"

    @property
    def icon_class(self):
        return self._EVENT_ICONS.get(self.event_type, self._DEFAULT_ICON)

    @property
    def css_modifier(self):
        return self.event_type.replace("_", "-")


class StorageLabel(TimestampedModel):
    storage = models.ForeignKey(
        Storage, on_delete=models.CASCADE, related_name="labels"
    )
    axis = models.CharField(max_length=6, choices=StorageLabelAxis.choices)
    index = models.PositiveIntegerField()
    name = models.CharField(max_length=100)

    class Meta:
        unique_together = ("storage", "axis", "index")

    def __str__(self):
        return f"{self.storage.name} {self.axis} {self.index}: {self.name}"
