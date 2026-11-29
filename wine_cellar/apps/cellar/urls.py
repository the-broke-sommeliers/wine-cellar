from django.urls import path

from wine_cellar.apps.cellar import views

urlpatterns = [
    path("cellars/", views.CellarListView.as_view(), name="cellar-list"),
    path("cellars/add/", views.CellarCreateView.as_view(), name="cellar-add"),
    path("cellars/switch/", views.CellarSwitchView.as_view(), name="cellar-switch"),
    path("cellars/<int:pk>/", views.CellarDetailView.as_view(), name="cellar-detail"),
    path(
        "cellars/<int:pk>/edit/", views.CellarUpdateView.as_view(), name="cellar-edit"
    ),
    path(
        "cellars/<int:pk>/delete/",
        views.CellarDeleteView.as_view(),
        name="cellar-delete",
    ),
    path(
        "cellars/<int:pk>/leave/", views.CellarLeaveView.as_view(), name="cellar-leave"
    ),
    path(
        "cellars/<int:pk>/members/<int:membership_pk>/",
        views.CellarMemberView.as_view(),
        name="cellar-member",
    ),
    path(
        "cellars/<int:pk>/settings/",
        views.MembershipSettingsView.as_view(),
        name="cellar-membership-settings",
    ),
    path(
        "cellars/<int:pk>/invite/",
        views.CellarInviteView.as_view(),
        name="cellar-invite",
    ),
    path(
        "cellars/<int:pk>/duplicates/",
        views.CellarDuplicatesView.as_view(),
        name="cellar-duplicates",
    ),
    path(
        "invitations/<int:pk>/revoke/",
        views.InvitationRevokeView.as_view(),
        name="cellar-invitation-revoke",
    ),
    path(
        "invite/<str:token>/",
        views.InvitationAcceptView.as_view(),
        name="cellar-invitation",
    ),
    path("wine/<int:pk>/link/", views.WineLinkView.as_view(), name="wine-link"),
    path(
        "wine/<int:pk>/merge/",
        views.WineMergeChooseView.as_view(),
        name="wine-merge-choose",
    ),
    path("wines/merge/", views.WineMergeView.as_view(), name="wine-merge"),
]
