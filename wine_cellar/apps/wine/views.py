import base64
import logging
import math
import uuid
from decimal import Decimal
from urllib.parse import urlencode

from django.conf import settings
from django.contrib.auth.decorators import login_not_required
from django.core.files.base import ContentFile
from django.db import IntegrityError, connections, models, transaction
from django.db.models import (
    Avg,
    Count,
    Max,
    Min,
    OuterRef,
    Prefetch,
    Q,
    Subquery,
    Sum,
)
from django.db.models.functions import Coalesce
from django.forms import model_to_dict
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.utils.formats import number_format
from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _
from django.views.generic import DeleteView, DetailView, FormView, TemplateView, View
from django_filters.views import FilterView

from wine_cellar.apps.storage.models import (
    StorageItem,
    StorageItemEvent,
    StorageItemEventType,
)
from wine_cellar.apps.user.views import get_user_settings
from wine_cellar.apps.wine.fields import OpenChoiceModelFormViewMixin
from wine_cellar.apps.wine.filters import WineFilter, WineMapFilter
from wine_cellar.apps.wine.forms import (
    AiTastingNotesForm,
    VintageForm,
    WineForm,
    WineTastingNoteForm,
    WineUploadAIForm,
    image_fields_map,
)
from wine_cellar.apps.wine.models import (
    ImageType,
    Vintage,
    Wine,
    WineImage,
    WineTastingNote,
)
from wine_cellar.apps.wine.serializers import WineAiSerializer
from wine_cellar.apps.wine.tasks import (
    generate_ai_food_pairings,
    generate_ai_tasting_notes,
    process_ai_wine_upload,
)
from wine_cellar.apps.wine.utils import (
    WINE_PREFILL_TIMEOUT,
    ai_enabled,
    ai_food_pairings_cache_key,
    ai_tasting_notes_cache_key,
    wine_prefill_cache,
    wine_to_json,
)

logger = logging.getLogger(__name__)


class HomePageView(TemplateView):
    template_name = "homepage.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        wines = Wine.objects.filter(user=self.request.user).count()
        wines_in_stock = (
            Wine.objects.filter(
                vintages__storageitem__isnull=False,
                vintages__storageitem__deleted=False,
            )
            .filter(user=self.request.user)
            .distinct()
            .count()
        )
        bottles_in_stock = StorageItem.objects.filter(
            deleted=False, vintage__wine__user=self.request.user
        ).count()
        countries = (
            Wine.objects.filter(user=self.request.user)
            .values_list("country")
            .distinct()
            .count()
        )
        oldest = (
            Vintage.objects.filter(wine__user=self.request.user, year__isnull=False)
            .order_by("year")
            .values_list("year", flat=True)
            .first()
        ) or "-"
        youngest = (
            Vintage.objects.filter(wine__user=self.request.user, year__isnull=False)
            .order_by("-year")
            .values_list("year", flat=True)
            .first()
        ) or "-"
        total_value = StorageItem.objects.aggregate(
            total=Sum(
                Coalesce("price", "vintage__price"),
                filter=Q(deleted=False, vintage__wine__user=self.request.user),
            )
        )["total"] or Decimal("0")
        total_value = total_value.quantize(Decimal("0"))
        user_settings = get_user_settings(self.request.user)
        currency = settings.CURRENCY_SYMBOLS.get(
            getattr(user_settings, "currency", "EUR"), "€"
        )

        formatted_price = number_format(total_value, use_l10n=True)
        total_value = f"{formatted_price}{currency}"

        context.update(
            {
                "wines": wines,
                "wines_in_stock": wines_in_stock,
                "bottles_in_stock": bottles_in_stock,
                "countries": countries,
                "oldest": oldest,
                "youngest": youngest,
                "total_value": total_value,
            }
        )
        return context


class WineChooseActionView(TemplateView):
    template_name = "wine_choose_action.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update({"ai_enabled": ai_enabled()})
        if barcode := self.request.GET.get("barcode"):
            context.update({"barcode": barcode})
            token = uuid.uuid4().hex
            wine_prefill_cache.set(
                f"wine_prefill_{token}",
                {
                    "status": "done",
                    "initial": {"barcode": barcode},
                    "images": {},
                    "user_id": self.request.user.pk,
                },
                timeout=WINE_PREFILL_TIMEOUT,
            )
            context.update({"prefill_token": token})
        return context


WINE_FIELDS = ["category", "country", "name", "wine_type", "location"]
VINTAGE_FIELDS = [
    "abv",
    "barcode",
    "comment",
    "tasting_notes",
    "year",
    "drink_by",
    "price",
    "rating",
]


def latest_vintage_prefetch():
    """Prefetch each wine's vintages (newest first) with their front image,
    so wine.latest_vintage/.image_thumbnail resolve with no extra queries."""
    return Prefetch(
        "vintages",
        queryset=Vintage.objects.order_by("-year").prefetch_related(
            Prefetch(
                "wineimage_set",
                queryset=WineImage.objects.filter(image_type=ImageType.FRONT),
                to_attr="_prefetched_front_images",
            )
        ),
        to_attr="_prefetched_vintages",
    )


class _DuplicateVintageYearError(IntegrityError):
    """Raised in place of a plain IntegrityError when the collision on
    saving a wine's vintage is specifically the (wine, year, user) unique
    constraint, so callers can show a vintage-specific message instead of
    the wine-level "already exists" one."""


class WineBaseView(OpenChoiceModelFormViewMixin, FormView):
    form_class = WineForm

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs.setdefault("user", self.request.user)
        return kwargs

    def get_wine_instance(self):
        raise NotImplementedError

    def get_vintage_instance(self, wine):
        raise NotImplementedError

    def _duplicate_wine_match(self, form):
        cleaned_data = form.cleaned_data
        size = cleaned_data.get("size")
        if not size:
            # size[0] only carries a pk once resolved to an *existing* Size
            # row - a brand-new not-yet-created size value can't collide
            # with anything, so skip the lookup entirely (see
            # OpenMultipleChoiceField / create_new_objects in
            # wine_cellar/apps/wine/fields.py:30-95).
            return None
        initial = {
            "name": cleaned_data.get("name"),
            "wine_type": cleaned_data.get("wine_type"),
            "size": size[0].pk,
            "country": cleaned_data.get("country"),
        }
        return _find_matching_wine(initial, self.request.user)

    def _add_duplicate_wine_error(self, form, match):
        form.add_error(
            None,
            format_html(
                "{} {}",
                _("A wine with these details already exists in your cellar:"),
                format_html(
                    '<a href="{}" target="_blank" rel="noopener noreferrer">{}</a>.',
                    match.get_absolute_url(),
                    match.name,
                ),
            ),
        )

    def update_wine_from_cleaned_data(self, form, wine=None):
        cleaned_data = form.cleaned_data
        user = self.request.user

        self.create_new_objects(form)

        for field in WINE_FIELDS:
            setattr(wine, field, cleaned_data[field])
        wine.size = cleaned_data["size"][0]
        wine.region = cleaned_data["region"][0] if cleaned_data["region"] else None
        wine.appellation = (
            cleaned_data["appellation"][0] if cleaned_data["appellation"] else None
        )
        wine.user = user
        is_new = wine.pk is None
        wine.save()

        for field in ["vineyard", "grapes", "food_pairings", "attributes", "source"]:
            related_manager = getattr(wine, field)
            if is_new:
                # A brand-new wine has no existing relations yet, so .set()'s
                # mandatory "fetch old ids" diff query would always come back
                # empty - add() skips that query entirely.
                if cleaned_data[field]:
                    related_manager.add(*cleaned_data[field])
            else:
                related_manager.set(cleaned_data[field])

        vintage = self.get_vintage_instance(wine)
        for field in VINTAGE_FIELDS:
            if field in form.fields:
                setattr(vintage, field, cleaned_data.get(field))
        vintage.user = user
        try:
            vintage.save()
        except IntegrityError as exc:
            raise _DuplicateVintageYearError from exc

        for form_field, image_type in image_fields_map.items():
            image = cleaned_data.get(form_field)
            if image is False or (image and not hasattr(image, "instance")):
                old = WineImage.objects.filter(
                    vintage=vintage, user=user, image_type=image_type
                ).first()
                if old:
                    # save=False: the row is deleted right below anyway, so
                    # the model re-save that save=True would trigger is waste.
                    old.image.delete(save=False)
                    old.thumbnail.delete(save=False)
                    old.delete()
            if image and not hasattr(image, "instance"):
                WineImage.objects.get_or_create(
                    image=image, vintage=vintage, user=user, image_type=image_type
                )
        return wine


class AiPrefillMixin:
    """Shared helpers for views that can be pre-filled from a completed AI
    wine-upload cache entry, identified by a ``prefill_token`` GET/POST param."""

    def _get_prefill_token(self):
        return self.request.POST.get("prefill_token") or self.request.GET.get(
            "prefill_token"
        )

    def _get_prefill_data(self):
        data = _get_owned_prefill_entry(self._get_prefill_token(), self.request.user)
        if not data or data.get("status") != "done":
            # Missing, expired, belonging to a different user, or not yet
            # (or no longer) finished processing - all behave like no token.
            return {}
        return data


_AI_IMAGE_FIELD_MAP = {"front": "image_front", "back": "image_back"}


def _ai_image_data_url(image):
    content_type = image.get("content_type") or "image/jpeg"
    return f"data:{content_type};base64,{image['data']}"


def _stash_pending_ai_images(initial, images):
    """Populate ``initial[form_field]`` with a _PendingAiImage placeholder for
    each AI-stashed image present in ``images`` (keyed "front"/"back")."""
    for key, form_field in _AI_IMAGE_FIELD_MAP.items():
        if stashed := images.get(key):
            initial[form_field] = _PendingAiImage(_ai_image_data_url(stashed))


def _apply_pending_ai_images(form, images):
    """Swap any still-pending _PendingAiImage cleaned_data values for the real
    stashed ContentFile, unless the user cleared or replaced them."""
    for key, form_field in _AI_IMAGE_FIELD_MAP.items():
        value = form.cleaned_data.get(form_field)
        # `False` means the user explicitly cleared it via the widget's clear
        # checkbox, and a real uploaded file means they replaced it - in both
        # cases the stashed AI image should not be applied.
        if value is False or (value and not isinstance(value, _PendingAiImage)):
            continue
        stashed = images.get(key)
        if not stashed:
            continue
        form.cleaned_data[form_field] = ContentFile(
            base64.b64decode(stashed["data"]), name=stashed["name"]
        )


class _PendingAiImage:
    """Placeholder ``initial`` value for an image stashed by the AI upload flow.

    It only exposes ``url`` (a data URI) so that ``NoFilenameClearableFileInput``
    renders its normal preview/clear-button UI for an image that hasn't actually
    been saved anywhere yet. It is never a real file - `_apply_pending_ai_images`
    swaps it out for the real, stashed ``ContentFile`` once the form is submitted.
    """

    def __init__(self, url):
        self.url = url


class WineCreateView(AiPrefillMixin, WineBaseView):
    template_name = "wine_create.html"
    success_url = reverse_lazy("wine-list")

    def get_initial(self):
        initial = super().get_initial()
        data = self._get_prefill_data()
        if data.get("initial"):
            initial.update(
                WineAiSerializer(self.request.user.pk).deserialize_ai_payload(
                    data["initial"]
                )
            )
        if token := self._get_prefill_token():
            initial["prefill_token"] = token
        _stash_pending_ai_images(initial, data.get("images", {}))
        return initial

    def get_wine_instance(self):
        return Wine()

    def get_vintage_instance(self, wine):
        return Vintage(wine=wine)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        images = self._get_prefill_data().get("images", {})
        context["ai_images_pending"] = bool(images)
        context["ai_image_front_name"] = images.get("front", {}).get("name")
        context["ai_image_back_name"] = images.get("back", {}).get("name")
        return context

    def form_valid(self, form):
        form_step = form.cleaned_data.get("form_step", 5)

        if form_step is None:
            form_step = 5
        if form_step == 5 or "save_finish" in self.request.POST:
            match = self._duplicate_wine_match(form)
            if match:
                self._add_duplicate_wine_error(form, match)
                return super().form_invalid(form)
            token = form.cleaned_data.get("prefill_token")
            prefill_data = self._get_prefill_data() if token else {}
            if prefill_data.get("images"):
                _apply_pending_ai_images(form, prefill_data["images"])
            try:
                with transaction.atomic():
                    wine = self.update_wine_from_cleaned_data(
                        form=form, wine=self.get_wine_instance()
                    )
                    StorageItemEvent.objects.create(
                        wine=wine,
                        wine_name=wine.name,
                        user=self.request.user,
                        event_type=StorageItemEventType.WINE_ADDED,
                    )
            except _DuplicateVintageYearError:
                form.add_error(
                    "year", _("A vintage with this year already exists for this wine.")
                )
                return super().form_invalid(form)
            except IntegrityError:
                match = self._duplicate_wine_match(form)
                if match:
                    self._add_duplicate_wine_error(form, match)
                else:
                    form.add_error(
                        None,
                        _("A wine with these details already exists in your cellar."),
                    )
                return super().form_invalid(form)
            if prefill_data:
                wine_prefill_cache.delete(f"wine_prefill_{token}")
            return super().form_valid(form)
        elif form_step < 5:
            form.data = form.data.copy()
            if "back" in self.request.POST:
                form.data["form_step"] = max(0, form.cleaned_data["form_step"] - 1)
            else:
                if form_step == 0:
                    match = self._duplicate_wine_match(form)
                    if match:
                        self._add_duplicate_wine_error(form, match)
                        return super().form_invalid(form)
                form.data["form_step"] = form.cleaned_data["form_step"] + 1
            return super().form_invalid(form)
        return super().form_invalid(form)


class WineUpdateView(WineBaseView):
    template_name = "wine_edit.html"

    def get_initial(self):
        self._wine = get_object_or_404(
            Wine, pk=self.kwargs["pk"], user=self.request.user
        )
        initial = {**super().get_initial(), **model_to_dict(self._wine)}
        vintage = self._wine.latest_vintage
        if vintage:
            initial["vintage_id"] = vintage.pk
            for field in VINTAGE_FIELDS:
                initial[field] = getattr(vintage, field)
        return initial

    def get_wine_instance(self):
        # get_initial() runs earlier in the same request (get_form_kwargs()
        # always calls it) and already fetched this exact row.
        if not hasattr(self, "_wine"):
            self._wine = get_object_or_404(
                Wine, pk=self.kwargs["pk"], user=self.request.user
            )
        return self._wine

    def get_vintage_instance(self, wine):
        return wine.latest_vintage or Vintage(wine=wine)

    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        # Edited per vintage via VintageUpdateView instead.
        del form.fields["tasting_notes"]
        return form

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["wine"] = self.get_wine_instance()
        return context

    def form_valid(self, form):
        wine = self.get_wine_instance()
        try:
            with transaction.atomic():
                self.update_wine_from_cleaned_data(form=form, wine=wine)
        except _DuplicateVintageYearError:
            form.add_error(
                "year", _("A vintage with this year already exists for this wine.")
            )
            return super().form_invalid(form)
        except IntegrityError:
            match = self._duplicate_wine_match(form)
            if match:
                self._add_duplicate_wine_error(form, match)
            else:
                form.add_error(
                    None,
                    _("A wine with these details already exists in your cellar."),
                )
            return super().form_invalid(form)
        # Cancel a pending AI job so it can't add pairings the user didn't see.
        wine_prefill_cache.delete(ai_food_pairings_cache_key(wine.pk))
        self.success_url = reverse_lazy("wine-detail", kwargs={"pk": wine.pk})
        return super().form_valid(form)


class WineDetailView(DetailView):
    template_name = "wine_detail.html"
    model = Wine

    def get_queryset(self):
        qs = (
            super()
            .get_queryset()
            .select_related(
                "region", "appellation", "size", "user", "user__user_settings"
            )
            .annotate(total_stock_count=_total_stock_count())
        )
        return qs.filter(user=self.request.user)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["vintages"] = self.object.vintages.order_by("-year").prefetch_related(
            Prefetch(
                "wineimage_set",
                queryset=WineImage.objects.filter(image_type=ImageType.FRONT),
                to_attr="_prefetched_front_images",
            )
        )
        context["tasting_notes"] = self.object.tasting_notes.select_related(
            "vintage"
        ).order_by("-created")
        context["ai_enabled"] = ai_enabled()
        return context


class WineTastingNoteFormView(FormView):
    template_name = "wine_tasting_note_form.html"
    form_class = WineTastingNoteForm

    def get_wine(self):
        if not hasattr(self, "_wine"):
            self._wine = get_object_or_404(
                Wine, pk=self.kwargs["wine_pk"], user=self.request.user
            )
        return self._wine

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["wine"] = self.get_wine()
        return kwargs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["wine"] = self.get_wine()
        return context

    def form_valid(self, form):
        tasting_note = form.save(commit=False)
        tasting_note.wine = self.get_wine()
        tasting_note.user = self.request.user
        tasting_note.save()
        return redirect("wine-detail", pk=tasting_note.wine_id)


class WineTastingNoteDeleteView(DeleteView):
    model = WineTastingNote
    template_name = "wine_tasting_note_confirm_delete.html"

    def get_queryset(self):
        return (
            super()
            .get_queryset()
            .filter(
                wine__pk=self.kwargs["wine_pk"],
                wine__user=self.request.user,
                user=self.request.user,
            )
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["wine"] = self.object.wine
        return context

    def get_success_url(self):
        return reverse("wine-detail", kwargs={"pk": self.object.wine_id})


def _total_stock_count() -> Count:
    return Count(
        "vintages__storageitem",
        filter=Q(vintages__storageitem__deleted=False),
        distinct=True,
    )


class WineListView(FilterView):
    model = Wine
    template_name = "wine_list.html"
    context_object_name = "wines"
    filterset_class = WineFilter
    paginate_by = 12

    def get_paginate_by(self, queryset):
        # At least paginate_by wines, rounded up to whole rows at the cap.
        max_per_row = get_user_settings(self.request.user).max_wines_per_row
        if not max_per_row:
            return self.paginate_by
        return math.ceil(self.paginate_by / max_per_row) * max_per_row

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        user_settings = get_user_settings(self.request.user)
        context["max_wines_per_row"] = user_settings.max_wines_per_row
        context["compact_wine_list"] = user_settings.compact_wine_list
        return context

    def get_queryset(self):
        qs = super().get_queryset().order_by("-created")
        # effective_price's two Avg()s each average a different relation
        # (storageitem vs. vintages directly) - combined into one annotate()
        # they'd share the "vintages" join with total_stock_count's Count(),
        # multiplying rows before aggregating (Django's classic "multiple
        # aggregations across multi-valued relations" fan-out) and skewing
        # every one of them for a wine with more than one vintage and/or
        # more than one stock item. Correlated subqueries can't fan out
        # into each other or into the Count() below, so each average stays
        # correct in isolation.
        storage_avg_price = (
            StorageItem.objects.filter(vintage__wine=OuterRef("pk"))
            .order_by()
            .values("vintage__wine")
            .annotate(avg_price=Avg("price"))
            .values("avg_price")
        )
        vintage_avg_price = (
            Vintage.objects.filter(wine=OuterRef("pk"))
            .order_by()
            .values("wine")
            .annotate(avg_price=Avg("price"))
            .values("avg_price")
        )
        qs = qs.annotate(
            effective_price=Coalesce(
                Subquery(storage_avg_price),
                Subquery(vintage_avg_price),
            ),
            total_stock_count=_total_stock_count(),
            # Max/Min are unaffected by join fan-out (repeating a value
            # doesn't change its max/min), so these are safe to keep as
            # ordinary annotations sharing the "vintages" join above.
            #
            # Matches latest_vintage's own "-year" pick, so sorting by it
            # agrees with what wine_card.html/wine_detail.html show as the
            # wine's (single, representative) vintage.
            vintage_year=Max("vintages__year"),
            # Soonest due date across all of the wine's vintages, for the
            # "Drink By" sort - matches the reminder feature's framing that
            # the most urgent vintage is the one that matters for sorting.
            next_drink_by=Min("vintages__drink_by"),
        )
        qs = qs.prefetch_related("grapes", latest_vintage_prefetch())
        return qs.filter(user=self.request.user)


class WineScanView(TemplateView):
    template_name = "wine_scan.html"


class WineScannedView(TemplateView):
    template_name = "wine_scanned.html"

    def dispatch(self, request, *args, **kwargs):
        barcode = self.kwargs["barcode"]
        # A 2-row slice distinguishes "exactly one match" from "more than
        # one" in a single query, instead of a separate count() + first().
        vintages = list(
            Vintage.objects.filter(
                barcode=barcode, wine__user=self.request.user
            ).select_related("wine")[:2]
        )
        if len(vintages) == 1:
            url = reverse("wine-detail", kwargs={"pk": vintages[0].wine.pk})
            return redirect(f"{url}?vintage={vintages[0].pk}")
        if len(vintages) > 1:
            return redirect(reverse("wine-scan-multiple", kwargs={"barcode": barcode}))

        return super().dispatch(request, *args, **kwargs)


class WineScanMultipleView(TemplateView):
    template_name = "wine_scan_multiple.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        barcode = self.kwargs["barcode"]
        vintages = list(
            Vintage.objects.filter(
                barcode=barcode, wine__user=self.request.user
            ).select_related("wine")
        )
        context.update(
            {
                "barcode": barcode,
                "same_wine": len({v.wine_id for v in vintages}) == 1,
                "vintages": vintages,
            }
        )
        return context


class WineDeleteView(DeleteView):
    model = Wine
    template_name = "wine_confirm_delete.html"
    success_url = reverse_lazy("wine-list")

    def get_queryset(self):
        qs = super().get_queryset()
        return qs.filter(user=self.request.user)

    def form_valid(self, form):
        self.object = self.get_object()
        success_url = self.get_success_url()
        with transaction.atomic():
            # Log before the cascade delete removes the StorageItems, so any
            # still-active bottle gets its own REMOVED event first.
            active_items = list(
                StorageItem.objects.filter(
                    vintage__wine=self.object, deleted=False
                ).select_related("vintage")
            )
            StorageItemEvent.objects.bulk_create(
                StorageItemEvent(
                    storage_item=item,
                    wine=self.object,
                    wine_name=self.object.name,
                    vintage=item.vintage,
                    vintage_year=item.vintage.year,
                    user=self.request.user,
                    event_type=StorageItemEventType.REMOVED,
                    note=_("Removed automatically because the wine was deleted."),
                )
                for item in active_items
            )
            StorageItemEvent.objects.create(
                wine=self.object,
                wine_name=self.object.name,
                user=self.request.user,
                event_type=StorageItemEventType.WINE_REMOVED,
            )
            self.object.delete()
        return redirect(success_url)


class VintageCreateView(AiPrefillMixin, FormView):
    template_name = "vintage_form.html"
    form_class = VintageForm

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs.setdefault("user", self.request.user)
        kwargs.setdefault("wine", self.get_wine())
        return kwargs

    def get_wine(self):
        if not hasattr(self, "_wine"):
            self._wine = get_object_or_404(
                Wine, pk=self.kwargs["wine_pk"], user=self.request.user
            )
        return self._wine

    def get_initial(self):
        initial = super().get_initial()
        data = self._get_prefill_data()
        ai_initial = data.get("initial", {})
        # The only VINTAGE_FIELDS the AI flow ever populates - a deliberately
        # narrower whitelist than VINTAGE_FIELDS so a careless future change to
        # WineAiSerializer.serialize_ai_payload can't silently start prefilling
        # comment/drink_by/price/rating here too.
        for field in ("year", "abv", "barcode"):
            if field in ai_initial:
                initial[field] = ai_initial[field]
        if token := self._get_prefill_token():
            initial["prefill_token"] = token
        _stash_pending_ai_images(initial, data.get("images", {}))
        return initial

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["wine"] = self.get_wine()
        return context

    def form_valid(self, form):
        wine = self.get_wine()
        cleaned_data = form.cleaned_data
        user = self.request.user
        token = cleaned_data.get("prefill_token")
        prefill_data = self._get_prefill_data() if token else {}
        if prefill_data.get("images"):
            _apply_pending_ai_images(form, prefill_data["images"])
            cleaned_data = form.cleaned_data
        vintage = Vintage(wine=wine, user=user)
        for field in VINTAGE_FIELDS:
            setattr(vintage, field, cleaned_data.get(field))
        try:
            with transaction.atomic():
                vintage.save()
                for form_field, image_type in image_fields_map.items():
                    image = cleaned_data.get(form_field)
                    if image and not hasattr(image, "instance"):
                        WineImage.objects.get_or_create(
                            image=image,
                            vintage=vintage,
                            user=user,
                            image_type=image_type,
                        )
        except IntegrityError:
            # Backstop for the race between clean_year()'s check and this
            # save() - clean_year() already catches the common case.
            form.add_error(
                "year", _("A vintage with this year already exists for this wine.")
            )
            return self.form_invalid(form)
        if prefill_data:
            wine_prefill_cache.delete(f"wine_prefill_{token}")
        self.success_url = reverse_lazy("wine-detail", kwargs={"pk": wine.pk})
        return super().form_valid(form)


class VintageUpdateView(FormView):
    template_name = "vintage_form.html"
    form_class = VintageForm

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        vintage = self.get_vintage()
        kwargs.setdefault("user", self.request.user)
        kwargs.setdefault("wine", vintage.wine)
        kwargs.setdefault("instance", vintage)
        return kwargs

    def get_vintage(self):
        if not hasattr(self, "_vintage"):
            self._vintage = get_object_or_404(
                Vintage,
                pk=self.kwargs["pk"],
                wine__pk=self.kwargs["wine_pk"],
                wine__user=self.request.user,
            )
        return self._vintage

    def get_initial(self):
        vintage = self.get_vintage()
        initial = super().get_initial()
        initial["vintage_id"] = vintage.pk
        for field in VINTAGE_FIELDS:
            initial[field] = getattr(vintage, field)
        return initial

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        vintage = self.get_vintage()
        context["wine"] = vintage.wine
        context["vintage"] = vintage
        return context

    def form_valid(self, form):
        vintage = self.get_vintage()
        cleaned_data = form.cleaned_data
        user = self.request.user
        for field in VINTAGE_FIELDS:
            setattr(vintage, field, cleaned_data.get(field))
        try:
            vintage.save()
        except IntegrityError:
            # Backstop for the race between clean_year()'s check and this
            # save() - clean_year() already catches the common case.
            form.add_error(
                "year", _("A vintage with this year already exists for this wine.")
            )
            return self.form_invalid(form)
        for form_field, image_type in image_fields_map.items():
            image = cleaned_data.get(form_field)
            existing = WineImage.objects.filter(
                vintage=vintage, user=user, image_type=image_type
            )
            if image is False or (image and not hasattr(image, "instance")):
                old = existing.first()
                if old:
                    old.image.delete(save=False)
                    old.thumbnail.delete(save=False)
                    old.delete()
            if image and not hasattr(image, "instance"):
                WineImage.objects.get_or_create(
                    image=image, vintage=vintage, user=user, image_type=image_type
                )
        self.success_url = reverse_lazy("wine-detail", kwargs={"pk": vintage.wine.pk})
        return super().form_valid(form)


class AiJobMixin:

    require_ai = True

    def get_ai_target(self):
        raise NotImplementedError

    def get_cache_key(self):
        raise NotImplementedError

    def dispatch(self, request, *args, **kwargs):
        if self.require_ai and not ai_enabled():
            raise Http404
        self.target = self.get_ai_target()
        self.cache_key = self.get_cache_key()
        return super().dispatch(request, *args, **kwargs)


class AiJobStartView(AiJobMixin, View):
    http_method_names = ["post"]
    task = None
    poll_url_name = None

    def post(self, request, *args, **kwargs):
        job_id = uuid.uuid4().hex
        wine_prefill_cache.set(
            self.cache_key,
            {"status": "pending", "user_id": request.user.pk, "job_id": job_id},
            timeout=WINE_PREFILL_TIMEOUT,
        )
        try:
            self.task.delay(self.target.pk, request.user.pk, job_id)
        except Exception:
            logger.exception("Failed to queue AI task %s", self.task.name)
            wine_prefill_cache.delete(self.cache_key)
            message = _("Could not start the AI request. Please try again.")
            return JsonResponse({"message": str(message)}, status=400)
        return JsonResponse({"poll_url": reverse(self.poll_url_name, kwargs=kwargs)})


class AiJobPollView(AiJobMixin, View):
    http_method_names = ["get"]

    def get_result(self):
        raise NotImplementedError

    def get(self, request, *args, **kwargs):
        entry = wine_prefill_cache.get(self.cache_key)
        if not entry or entry.get("user_id") != request.user.pk:
            return JsonResponse(
                {"status": "error", "message": str(_("This AI request has expired."))}
            )
        status = entry.get("status")
        if status == "done":
            return JsonResponse({"status": "done", **self.get_result()})
        if status == "error":
            return JsonResponse(
                {"status": "error", "message": entry.get("message", "")}
            )
        return JsonResponse({"status": "pending"})


class VintageAiTastingNotesMixin(AiJobMixin):
    def get_ai_target(self):
        return get_object_or_404(
            Vintage.objects.select_related("wine"),
            pk=self.kwargs["pk"],
            wine__pk=self.kwargs["wine_pk"],
            wine__user=self.request.user,
        )

    def get_cache_key(self):
        return ai_tasting_notes_cache_key(self.target.pk)


class VintageAiTastingNotesView(VintageAiTastingNotesMixin, AiJobStartView):
    task = generate_ai_tasting_notes
    poll_url_name = "vintage-ai-tasting-notes-poll"


class VintageAiTastingNotesPollView(VintageAiTastingNotesMixin, AiJobPollView):
    def get_result(self):
        return {"text": self.target.ai_tasting_notes}


class VintageAiTastingNotesEditView(VintageAiTastingNotesMixin, FormView):
    template_name = "vintage_ai_tasting_notes_form.html"
    form_class = AiTastingNotesForm
    require_ai = False

    def get_initial(self):
        return {"ai_tasting_notes": self.target.ai_tasting_notes}

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["wine"] = self.target.wine
        context["vintage"] = self.target
        return context

    def form_valid(self, form):
        self.target.ai_tasting_notes = form.cleaned_data["ai_tasting_notes"]
        self.target.save(update_fields=["ai_tasting_notes"])
        wine_prefill_cache.delete(self.cache_key)
        return redirect("wine-detail", pk=self.target.wine_id)


class VintageAiTastingNotesDeleteView(VintageAiTastingNotesMixin, View):
    http_method_names = ["post"]
    require_ai = False

    def post(self, request, *args, **kwargs):
        self.target.ai_tasting_notes = ""
        self.target.save(update_fields=["ai_tasting_notes"])
        wine_prefill_cache.delete(self.cache_key)
        return redirect("wine-detail", pk=self.target.wine_id)


class WineAiFoodPairingsMixin(AiJobMixin):
    def get_ai_target(self):
        return get_object_or_404(Wine, pk=self.kwargs["pk"], user=self.request.user)

    def get_cache_key(self):
        return ai_food_pairings_cache_key(self.target.pk)


class WineAiFoodPairingsView(WineAiFoodPairingsMixin, AiJobStartView):
    task = generate_ai_food_pairings
    poll_url_name = "wine-ai-food-pairings-poll"


class WineAiFoodPairingsPollView(WineAiFoodPairingsMixin, AiJobPollView):
    def get_result(self):
        return {"items": [str(p) for p in self.target.food_pairings.all()]}


class WineFoodPairingsDeleteView(WineAiFoodPairingsMixin, View):
    http_method_names = ["post"]
    require_ai = False

    def post(self, request, *args, **kwargs):
        self.target.food_pairings.clear()
        wine_prefill_cache.delete(self.cache_key)
        return redirect("wine-detail", pk=self.target.pk)


class VintageDeleteView(DeleteView):
    model = Vintage
    template_name = "vintage_confirm_delete.html"

    def get_queryset(self):
        return Vintage.objects.filter(
            wine__pk=self.kwargs["wine_pk"], wine__user=self.request.user
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["wine"] = self.object.wine
        context["active_stock_count"] = StorageItem.objects.filter(
            vintage=self.object, deleted=False
        ).count()
        return context

    def get_success_url(self):
        return reverse_lazy("wine-detail", kwargs={"pk": self.object.wine.pk})

    def form_valid(self, form):
        vintage = self.object
        wine = vintage.wine
        if wine.vintages.count() <= 1:
            form.add_error(
                None,
                _(
                    "Cannot delete the last vintage. Delete the wine instead"
                    " to remove it entirely."
                ),
            )
            return self.form_invalid(form)
        success_url = self.get_success_url()
        with transaction.atomic():
            # Log before the cascade delete removes the StorageItems, so any
            # still-active bottle gets its own REMOVED event first - same
            # pattern as WineDeleteView.form_valid.
            active_items = list(
                StorageItem.objects.filter(
                    vintage=vintage, deleted=False
                ).select_related("vintage")
            )
            StorageItemEvent.objects.bulk_create(
                StorageItemEvent(
                    storage_item=item,
                    wine=wine,
                    wine_name=wine.name,
                    vintage=vintage,
                    vintage_year=vintage.year,
                    user=self.request.user,
                    event_type=StorageItemEventType.REMOVED,
                    note=_("Removed automatically because the vintage was deleted."),
                )
                for item in active_items
            )
            StorageItemEvent.objects.create(
                wine=wine,
                wine_name=wine.name,
                vintage=vintage,
                vintage_year=vintage.year,
                user=self.request.user,
                event_type=StorageItemEventType.VINTAGE_REMOVED,
            )
            self.object.delete()
        return redirect(success_url)


class WineMapView(FilterView):
    template_name = "wine_map.html"
    filterset_class = WineMapFilter

    def get_queryset(self):
        return Wine.objects.none()


class WineMapDataView(View):
    def get(self, request):
        qs = (
            Wine.objects.filter(user=request.user)
            .prefetch_related(latest_vintage_prefetch())
            .annotate(total_stock_count=_total_stock_count())
        )
        wines_qs = WineMapFilter(request.GET, queryset=qs, request=request).qs

        return JsonResponse({"wines": [wine_to_json(w) for w in wines_qs]})


def _get_owned_prefill_entry(token, user):
    if not token:
        return None
    data = wine_prefill_cache.get(f"wine_prefill_{token}")
    if not data or data.get("user_id") != user.pk:
        return None
    return data


def _unique_wine_constraint_fields():
    """Derive the match fields from Wine.Meta's "unique wine" constraint
    itself (minus "user", which _find_matching_wine filters by separately)
    instead of hand-duplicating the field list, so the two can't drift."""
    for constraint in Wine._meta.constraints:
        if isinstance(constraint, models.UniqueConstraint) and (
            constraint.name == "unique wine"
        ):
            return tuple(f for f in constraint.fields if f != "user")
    raise LookupError('Wine model is missing its "unique wine" UniqueConstraint')


_WINE_MATCH_FIELDS = _unique_wine_constraint_fields()


def _find_matching_wine(initial, user, case_insensitive=False):
    """Return the existing Wine matching the AI-extracted ``initial`` payload's
    unique-constraint fields, or None if AI didn't extract all of them or no
    match exists. Exact match mirroring Wine.Meta's "unique wine" constraint
    - not fuzzy, by design - except ``name`` is matched case-insensitively
    when ``case_insensitive`` is set, since the AI extraction isn't guaranteed
    to return the same casing for the same label on repeat scans."""
    if not all(field in initial for field in _WINE_MATCH_FIELDS):
        return None
    name_lookup = {"name__iexact" if case_insensitive else "name": initial["name"]}
    return Wine.objects.filter(
        user=user,
        wine_type=initial["wine_type"],
        size_id=initial["size"],
        country=initial["country"],
        **name_lookup,
    ).first()


class WineUploadAIView(FormView):
    template_name = "wine_upload_ai.html"
    form_class = WineUploadAIForm

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update({"ai_enabled": ai_enabled()})
        return context

    @staticmethod
    def _encode_image(image):
        if not image:
            return None
        return {
            "data": base64.b64encode(image.read()).decode(),
            "name": image.name,
            "content_type": image.content_type or "image/jpeg",
        }

    def form_valid(self, form):
        data = form.cleaned_data
        source = data.get("source")
        if source == "menu":
            front = self._encode_image(data.get("menu"))
            back = None
        else:
            front = self._encode_image(data.get("front"))
            back = self._encode_image(data.get("back"))

        token = uuid.uuid4().hex
        wine_prefill_cache.set(
            f"wine_prefill_{token}",
            {"status": "pending", "user_id": self.request.user.pk},
            timeout=WINE_PREFILL_TIMEOUT,
        )
        try:
            process_ai_wine_upload.delay(
                token=token,
                user_id=self.request.user.pk,
                front=front,
                back=back,
                use_as_wine_images=(
                    source != "menu" and data.get("use_as_wine_images")
                ),
                barcode=self.request.GET.get("barcode"),
                source=source,
                hint=data.get("hint") if source == "menu" else None,
            )
        except Exception:
            logger.exception("Failed to queue AI wine upload task")
            wine_prefill_cache.delete(f"wine_prefill_{token}")
            return JsonResponse(
                {
                    "errors": {
                        "__all__": [
                            str(_("Could not start the AI request. Please try again."))
                        ]
                    }
                },
                status=400,
            )

        return JsonResponse(
            {"poll_url": reverse("wine-ai-upload-poll", kwargs={"token": token})}
        )

    def form_invalid(self, form):
        return JsonResponse({"errors": form.errors.get_json_data()}, status=400)


class WineUploadAIPollView(View):
    def get(self, request, *args, **kwargs):
        entry = _get_owned_prefill_entry(self.kwargs["token"], request.user)
        if not entry:
            return JsonResponse(
                {
                    "status": "error",
                    "message": str(_("This AI request has expired.")),
                }
            )
        if entry.get("status") == "done":
            token = self.kwargs["token"]
            if _find_matching_wine(
                entry.get("initial", {}), request.user, case_insensitive=True
            ):
                redirect_url = reverse(
                    "wine-ai-existing-match", kwargs={"token": token}
                )
            else:
                redirect_url = (
                    f"{reverse('wine-add')}?{urlencode({'prefill_token': token})}"
                )
            return JsonResponse({"status": "done", "redirect": redirect_url})
        if entry.get("status") == "error":
            return JsonResponse(
                {"status": "error", "message": entry.get("message", "")}
            )
        return JsonResponse({"status": "pending", "stage": entry.get("stage")})


class WineAiExistingMatchView(View):
    template_name = "wine_ai_existing_match.html"

    def get(self, request, *args, **kwargs):
        token = self.kwargs["token"]
        fallback = f"{reverse('wine-add')}?{urlencode({'prefill_token': token})}"
        entry = _get_owned_prefill_entry(token, request.user)
        if not entry or entry.get("status") != "done":
            return redirect(fallback)
        ai_initial = entry.get("initial", {})
        match = _find_matching_wine(ai_initial, request.user, case_insensitive=True)
        if not match:
            # Stale/tampered token, or the matching wine was deleted/edited
            # since the poll redirect was computed - fall back gracefully.
            return redirect(fallback)
        context = {"wine": match, "prefill_token": token}
        ai_name = ai_initial.get("name")
        if ai_name is not None and ai_name != match.name:
            context["name_case_differs"] = True
        year = ai_initial.get("year")
        if (
            year is not None
            and Vintage.objects.filter(
                wine=match, user=request.user, year=year
            ).exists()
        ):
            context["existing_vintage_year"] = year
        return render(request, self.template_name, context)


@login_not_required
def health_check(request):
    db_ok = all(conn.cursor().execute("SELECT 1") for conn in connections.all())
    status_code = 200 if db_ok else 503
    return JsonResponse({"status": "ok" if db_ok else "unhealthy"}, status=status_code)
