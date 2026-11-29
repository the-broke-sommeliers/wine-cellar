from django.contrib import admin

from wine_cellar.apps.cellar.models import (
    Cellar,
    CellarInvitation,
    CellarMembership,
)


class CellarMembershipInline(admin.TabularInline):
    model = CellarMembership
    extra = 0
    fields = ["user", "role", "notifications", "joined"]
    readonly_fields = ["joined"]


@admin.register(Cellar)
class CellarAdmin(admin.ModelAdmin):
    list_display = ["name", "currency", "created"]
    search_fields = ["name"]
    inlines = [CellarMembershipInline]


@admin.register(CellarInvitation)
class CellarInvitationAdmin(admin.ModelAdmin):
    list_display = ["cellar", "email", "status", "expires_at", "invited_by"]
    list_filter = ["status"]
    readonly_fields = ["token", "accepted_by", "created"]
