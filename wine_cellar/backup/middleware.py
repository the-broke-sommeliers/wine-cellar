from contextlib import ExitStack

from django.conf import settings
from django.http import HttpResponse
from django.utils.translation import gettext as _

from wine_cellar.backup.maintenance import (
    MaintenanceActive,
    application_write,
    application_write_scope,
    get_maintenance_state,
)


class BackupMaintenanceMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.method == "POST" and request.path_info == "/admin/backups/inspect/":
            from wine_cellar.backup.admin_views import BackupUploadLimit

            request.upload_handlers.insert(0, BackupUploadLimit(request))
        directory = settings.BACKUP_COORDINATION_DIR
        if not directory:
            return self.get_response(request)
        if (
            request.method == "GET"
            and request.path_info == "/admin/backups/status/"
            and request.headers.get("X-Backup-Status-Token")
        ):
            from wine_cellar.backup.admin_views import restore_status

            return restore_status(request)

        with ExitStack() as locks:
            try:
                locks.enter_context(application_write(directory))
            except MaintenanceActive:
                if (
                    request.method == "GET"
                    and request.path_info == "/admin/backups/status/"
                ):
                    state = get_maintenance_state(directory)
                    if state and state["operation"] == "backup":
                        from wine_cellar.backup.admin_views import maintenance_status

                        return maintenance_status(request)
                    if state and state["operation"] == "restore":
                        from wine_cellar.backup.admin_views import restore_status

                        return restore_status(request)
                return HttpResponse(
                    _("The application is temporarily unavailable for maintenance."),
                    status=503,
                    headers={"Retry-After": "30"},
                )
            with application_write_scope(directory):
                response = self.get_response(request)
            if response.streaming:
                response._resource_closers.append(locks.pop_all().close)
            return response
