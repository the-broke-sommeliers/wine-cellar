import json

from django import forms
from django.utils.translation import gettext_lazy as _

from wine_cellar.apps.cellar.models import Cellar
from wine_cellar.apps.cellar.scoping import user_cellars, visible_storages
from wine_cellar.apps.storage.models import Storage


class StorageChoiceField(forms.ModelChoiceField):
    show_cellar = False

    def label_from_instance(self, obj):
        if self.show_cellar:
            return f"{obj.cellar.name} / {obj.name}"
        return obj.name


class StorageForm(forms.Form):
    def __init__(self, *args, user=None, default_cellar=None, **kwargs):
        super().__init__(*args, **kwargs)
        if user is None:
            del self.fields["cellar"]
            return
        cellars = list(user_cellars(user))
        self.fields["cellar"].queryset = Cellar.objects.filter(
            pk__in=[c.pk for c in cellars]
        )
        self.default_cellar = default_cellar
        if default_cellar is not None:
            self.initial.setdefault("cellar", default_cellar.pk)
        if len(cellars) <= 1:
            self.fields["cellar"].widget = forms.HiddenInput()

    def clean_cellar(self):
        return self.cleaned_data.get("cellar") or self.default_cellar

    cellar = forms.ModelChoiceField(
        queryset=Cellar.objects.none(),
        required=False,
        empty_label=None,
        label=_("Cellar"),
        help_text=_("The cellar this storage belongs to."),
    )
    name = forms.CharField(
        max_length=100,
        label=_("Storage Name"),
        help_text=_("Enter the name of the storage."),
    )
    description = forms.CharField(
        required=False,
        label=_("Storage Description"),
        help_text=_("Enter a description of the storage."),
    )
    location = forms.CharField(
        max_length=100,
        label=_("Location"),
        help_text=_("Enter the location of the storage."),
    )
    rows = forms.IntegerField(
        min_value=0,
        required=False,
        label=_("Number of Rows"),
        help_text=_("Enter the number of rows in the storage."),
    )
    columns = forms.IntegerField(
        min_value=0,
        required=False,
        label=_("Number of Columns"),
        help_text=_("Enter the number of columns in the storage."),
    )
    swap_axes = forms.BooleanField(
        required=False,
        label=_("Show Columns First"),
        help_text=_(
            "Group the storage view by column instead of row, e.g. if you"
            " organize by column rather than by shelf."
        ),
    )
    row_labels_enabled = forms.BooleanField(
        required=False,
        initial=True,
        label=_("Show Row Labels"),
        help_text=_('Display and allow naming individual rows (e.g. "Top Shelf").'),
    )
    column_labels_enabled = forms.BooleanField(
        required=False,
        initial=True,
        label=_("Show Column Labels"),
        help_text=_('Display and allow naming individual columns (e.g. "Left Bin").'),
    )


class StockForm(forms.Form):
    def __init__(self, *args, **kwargs):
        self.user = kwargs.pop("user")
        self.storage_item = kwargs.pop("storage_item", None)
        super().__init__(*args, **kwargs)
        storages = (
            visible_storages(self.user)
            .select_related("cellar")
            .order_by("cellar__name", "cellar_id", "name")
        )
        field = self.fields["storage"]
        field.queryset = storages
        cellars = {s.cellar_id: s.cellar for s in storages}
        field.show_cellar = len(cellars) > 1
        currencies = {c.currency_symbol for c in cellars.values()}
        if len(currencies) == 1:
            self.fields["price"].help_text = _(
                "Enter the price of the bottle in %(currency)s."
            ) % {"currency": currencies.pop()}
        else:
            self.fields["price"].help_text = _(
                "Enter the price of the bottle in the currency of the"
                " storage's cellar."
            )

    storage = StorageChoiceField(
        queryset=Storage.objects.none(),
        help_text=_("Enter the name of the storage."),
    )
    quantity = forms.IntegerField(
        required=False,
        min_value=1,
        initial=1,
        label=_("Quantity"),
        help_text=_("How many bottles to add."),
    )
    slots = forms.CharField(required=False, widget=forms.HiddenInput())
    price = forms.DecimalField(
        required=False,
        max_digits=6,
        decimal_places=2,
        localize=True,
    )

    def clean_slots(self):
        raw_slots = self.cleaned_data.get("slots")
        try:
            slots = json.loads(raw_slots) if raw_slots else []
        except (TypeError, ValueError):
            raise forms.ValidationError(
                _("Invalid slot selection."), code="invalid_slots"
            )
        if not isinstance(slots, list) or not all(
            isinstance(pair, list)
            and len(pair) == 2
            and all(isinstance(value, int) for value in pair)
            for pair in slots
        ):
            raise forms.ValidationError(
                _("Invalid slot selection."), code="invalid_slots"
            )
        pairs = [tuple(pair) for pair in slots]
        if len(pairs) != len(set(pairs)):
            raise forms.ValidationError(
                _("The same slot was selected more than once."),
                code="duplicate_slot",
            )
        return pairs

    def clean(self):
        cleaned_data = super().clean()
        storage = cleaned_data.get("storage")
        slots = cleaned_data.get("slots")
        if not storage or slots is None:
            return cleaned_data

        if self.storage_item is None:
            # Adding one or more new bottles.
            if storage.is_unlimited:
                # Defaults to a single bottle if left blank.
                cleaned_data["quantity"] = cleaned_data.get("quantity") or 1
            elif not slots:
                raise forms.ValidationError(
                    _("Select at least one slot."), code="no_slots_selected"
                )
            elif not set(slots) <= set(storage.free_slots()):
                raise forms.ValidationError(
                    _(
                        "One or more of the selected slots are no longer free."
                        " Please reselect."
                    ),
                    code="slot_occupied",
                )
        else:
            # Moving/editing an existing bottle.
            if storage.is_unlimited:
                if slots:
                    raise forms.ValidationError(
                        _("The selected storage has no rows or columns."),
                        code="redundant_slot",
                    )
            elif len(slots) != 1:
                raise forms.ValidationError(
                    _("Select a slot for this bottle."), code="no_slots_selected"
                )
            elif not set(slots) <= set(
                storage.free_slots(exclude_item=self.storage_item)
            ):
                row, column = slots[0]
                raise forms.ValidationError(
                    _(
                        "The selected slot (row: %(row)s, column: %(column)s)"
                        " is already occupied in the storage."
                    ),
                    code="slot_occupied",
                    params={"row": row, "column": column},
                )
        return cleaned_data


class StockOpenForm(forms.Form):
    note = forms.CharField(
        label=_("Note"),
        required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text=_("Why are you opening this bottle? (e.g. birthday dinner)"),
    )
    drink_in_days = forms.IntegerField(
        label=_("Drink Reminder"),
        required=False,
        min_value=1,
        help_text=_(
            "Send a reminder to drink the rest of this bottle by this many days."
        ),
    )
