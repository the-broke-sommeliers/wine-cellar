"""
URL configuration for wine_cellar project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.0/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""

from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path
from django.views.i18n import JavaScriptCatalog

from wine_cellar.apps.storage.views import (
    StorageCreateView,
    StorageDeleteView,
    StorageDetailView,
    StorageItemAddView,
    StorageItemConsumeView,
    StorageItemDeleteView,
    StorageItemHistoryView,
    StorageItemOpenView,
    StorageItemSwapView,
    StorageItemUndoOpenView,
    StorageItemUpdateView,
    StorageLabelsView,
    StorageListView,
    StorageUpdateView,
)
from wine_cellar.apps.user.views import UserSettingsView, WhatsNewDismissView
from wine_cellar.apps.wine.views import (
    HomePageView,
    VintageAiTastingNotesDeleteView,
    VintageAiTastingNotesEditView,
    VintageAiTastingNotesPollView,
    VintageAiTastingNotesView,
    VintageCreateView,
    VintageDeleteView,
    VintageUpdateView,
    WineAiExistingMatchView,
    WineAiFoodPairingsPollView,
    WineAiFoodPairingsView,
    WineChooseActionView,
    WineCreateView,
    WineDeleteView,
    WineDetailView,
    WineFoodPairingsDeleteView,
    WineListView,
    WineMapDataView,
    WineMapView,
    WineScanMultipleView,
    WineScannedView,
    WineScanView,
    WineUpdateView,
    WineUploadAIPollView,
    WineUploadAIView,
    health_check,
)
from wine_cellar.backup import admin_views as backup_admin

urlpatterns = [
    path(
        "admin/backups/",
        admin.site.admin_view(backup_admin.backup_index),
        name="backup-admin",
    ),
    path(
        "admin/backups/status/",
        admin.site.admin_view(backup_admin.backup_status),
        name="backup-status",
    ),
    path(
        "admin/backups/inspect/",
        admin.site.admin_view(backup_admin.backup_inspect),
        name="backup-inspect",
    ),
    path(
        "admin/backups/restore/<str:job_id>/",
        admin.site.admin_view(backup_admin.backup_restore),
        name="backup-restore",
    ),
    path(
        "admin/backups/discard/<str:job_id>/",
        admin.site.admin_view(backup_admin.backup_discard),
        name="backup-discard",
    ),
    path(
        "admin/backups/download/<str:filename>/",
        admin.site.admin_view(backup_admin.backup_download),
        name="backup-download",
    ),
    path("admin/", admin.site.urls),
    path("accounts/", include("allauth.urls")),
    path("user/settings/", UserSettingsView.as_view(), name="user-settings"),
    path("whats-new/dismiss/", WhatsNewDismissView.as_view(), name="whats-new-dismiss"),
    path("storages/", StorageListView.as_view(), name="storage-list"),
    path("storage/<int:pk>", StorageDetailView.as_view(), name="storage-detail"),
    path("storage/add/", StorageCreateView.as_view(), name="storage-add"),
    path("storage/delete/<int:pk>", StorageDeleteView.as_view(), name="storage-delete"),
    path("storage/edit/<int:pk>", StorageUpdateView.as_view(), name="storage-edit"),
    path(
        "storage/<int:pk>/labels/<str:axis>/",
        StorageLabelsView.as_view(),
        name="storage-labels",
    ),
    path("stock/add/<int:pk>", StorageItemAddView.as_view(), name="stock-add"),
    path("stock/edit/<int:pk>", StorageItemUpdateView.as_view(), name="stock-edit"),
    path("stock/delete/<int:pk>", StorageItemDeleteView.as_view(), name="stock-delete"),
    path("stock/open/<int:pk>", StorageItemOpenView.as_view(), name="stock-open"),
    path(
        "stock/consume/<int:pk>", StorageItemConsumeView.as_view(), name="stock-consume"
    ),
    path(
        "stock/undo-open/<int:pk>",
        StorageItemUndoOpenView.as_view(),
        name="stock-undo-open",
    ),
    path("stock/swap/", StorageItemSwapView.as_view(), name="stock-swap"),
    path("wine/add/choose", WineChooseActionView.as_view(), name="wine-add-choose"),
    path("wine/add/", WineCreateView.as_view(), name="wine-add"),
    path("wine/ai/", WineUploadAIView.as_view(), name="wine-ai-upload"),
    path(
        "wine/ai/status/<str:token>/poll/",
        WineUploadAIPollView.as_view(),
        name="wine-ai-upload-poll",
    ),
    path(
        "wine/ai/status/<str:token>/existing/",
        WineAiExistingMatchView.as_view(),
        name="wine-ai-existing-match",
    ),
    path("wine/<int:pk>", WineDetailView.as_view(), name="wine-detail"),
    path("wine/edit/<int:pk>", WineUpdateView.as_view(), name="wine-edit"),
    path("wine/delete/<int:pk>", WineDeleteView.as_view(), name="wine-delete"),
    path("wines/", WineListView.as_view(), name="wine-list"),
    path("wine/scan", WineScanView.as_view(), name="wine-scan"),
    path("wine/scan/<str:barcode>", WineScannedView.as_view(), name="wine-scan"),
    path(
        "wine/scan-multiple/<str:barcode>",
        WineScanMultipleView.as_view(),
        name="wine-scan-multiple",
    ),
    path(
        "wine/<int:wine_pk>/vintage/add/",
        VintageCreateView.as_view(),
        name="vintage-add",
    ),
    path(
        "wine/<int:wine_pk>/vintage/<int:pk>/edit/",
        VintageUpdateView.as_view(),
        name="vintage-edit",
    ),
    path(
        "wine/<int:wine_pk>/vintage/<int:pk>/delete/",
        VintageDeleteView.as_view(),
        name="vintage-delete",
    ),
    path(
        "wine/<int:wine_pk>/vintage/<int:pk>/ai-tasting-notes/",
        VintageAiTastingNotesView.as_view(),
        name="vintage-ai-tasting-notes",
    ),
    path(
        "wine/<int:wine_pk>/vintage/<int:pk>/ai-tasting-notes/poll/",
        VintageAiTastingNotesPollView.as_view(),
        name="vintage-ai-tasting-notes-poll",
    ),
    path(
        "wine/<int:wine_pk>/vintage/<int:pk>/ai-tasting-notes/edit/",
        VintageAiTastingNotesEditView.as_view(),
        name="vintage-ai-tasting-notes-edit",
    ),
    path(
        "wine/<int:wine_pk>/vintage/<int:pk>/ai-tasting-notes/delete/",
        VintageAiTastingNotesDeleteView.as_view(),
        name="vintage-ai-tasting-notes-delete",
    ),
    path(
        "wine/<int:pk>/ai-food-pairings/",
        WineAiFoodPairingsView.as_view(),
        name="wine-ai-food-pairings",
    ),
    path(
        "wine/<int:pk>/ai-food-pairings/poll/",
        WineAiFoodPairingsPollView.as_view(),
        name="wine-ai-food-pairings-poll",
    ),
    path(
        "wine/<int:pk>/food-pairings/delete/",
        WineFoodPairingsDeleteView.as_view(),
        name="wine-food-pairings-delete",
    ),
    path("wines/map", WineMapView.as_view(), name="wine-map"),
    path("wines/map/data", WineMapDataView.as_view(), name="wine-map-data"),
    path("storage/history", StorageItemHistoryView.as_view(), name="stock-history"),
    path("health/", health_check, name="health_check"),
    path("", HomePageView.as_view(), name="homepage"),
    path("jsi18n/", JavaScriptCatalog.as_view(), name="javascript-catalog"),
]

if settings.DEBUG:
    try:
        import debug_toolbar  # noqa: F401
    except ImportError:
        pass
    else:
        urlpatterns += [
            path("__debug__/", include(debug_toolbar.urls)),
        ]
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
