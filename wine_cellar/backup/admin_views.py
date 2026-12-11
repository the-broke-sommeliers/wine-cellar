import errno
import hashlib
import logging
import os
import stat
import tempfile

from django.conf import settings
from django.contrib import admin, messages
from django.contrib.auth import (
    BACKEND_SESSION_KEY,
    HASH_SESSION_KEY,
    SESSION_KEY,
    get_user_model,
)
from django.contrib.sessions.backends.db import SessionStore
from django.contrib.sessions.models import Session
from django.core import signing
from django.core.exceptions import PermissionDenied
from django.core.files.uploadedfile import UploadedFile
from django.core.files.uploadhandler import (
    FileUploadHandler,
    StopFutureHandlers,
    StopUpload,
)
from django.http import FileResponse, Http404, HttpResponseNotAllowed, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import constant_time_compare
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from wine_cellar.backup.archive import DEFAULT_MAX_UNCOMPRESSED_SIZE
from wine_cellar.backup.jobs import (
    ARCHIVE_NAME,
    JOB_ID,
    discard_inspection,
    get_job,
    inspection_for_restore,
    list_archives,
    list_jobs,
    queue_backup,
    queue_inspection,
    queue_restore,
)
from wine_cellar.backup.service import configured_directory

logger = logging.getLogger(__name__)
MAX_UPLOAD_SIZE = DEFAULT_MAX_UNCOMPRESSED_SIZE + 256 * 1024**2


class BackupUploadLimit(FileUploadHandler):
    def __init__(self, request):
        super().__init__(request)
        self.bytes_received = 0

    def new_file(self, *args, **kwargs):
        super().new_file(*args, **kwargs)
        temporary = tempfile.NamedTemporaryFile(
            prefix=".inspection-upload-", dir=configured_directory("BACKUP_DIRECTORY")
        )
        self.file = UploadedFile(
            temporary, self.file_name, self.content_type, 0, self.charset
        )
        raise StopFutureHandlers()

    def receive_data_chunk(self, raw_data, start):
        self.bytes_received += len(raw_data)
        if self.bytes_received > MAX_UPLOAD_SIZE:
            self.request.backup_upload_too_large = True
            raise StopUpload(connection_reset=False)
        self.file.write(raw_data)

    def file_complete(self, file_size):
        self.file.seek(0)
        self.file.size = file_size
        return self.file

    def upload_interrupted(self):
        if hasattr(self, "file"):
            self.file.close()


def _require_superuser(request):
    if not request.user.is_active or not request.user.is_superuser:
        raise PermissionDenied


@never_cache
def backup_index(request):
    _require_superuser(request)
    if request.method == "POST":
        try:
            queue_backup(request.user)
        except Exception:
            logger.exception("Could not start an admin backup")
            messages.error(
                request, _("Could not start the backup. Check the server logs.")
            )
    elif request.method != "GET":
        return HttpResponseNotAllowed(["GET", "POST"])
    return _render_backup_index(request)


def _render_backup_index(request, *, restore_status=None):
    try:
        jobs = list_jobs()
        archives = list_archives()
    except (OSError, ValueError):
        logger.exception("Backup storage is unavailable")
        messages.error(
            request, _("Backup storage is unavailable. Check the server logs.")
        )
        jobs = []
        archives = []
    context = {
        **admin.site.each_context(request),
        "title": _("Backups (beta)"),
        "jobs": jobs,
        "archives": archives,
        "restore_status": restore_status,
    }
    return render(request, "admin/backups.html", context)


@require_POST
@never_cache
def backup_inspect(request):
    _require_superuser(request)
    upload = request.FILES.get("archive")
    if getattr(request, "backup_upload_too_large", False):
        messages.error(request, _("The uploaded backup exceeds the size limit."))
    elif upload is None:
        messages.error(request, _("Select a backup ZIP file."))
    elif upload.size > MAX_UPLOAD_SIZE:
        messages.error(request, _("The uploaded backup exceeds the size limit."))
    else:
        try:
            queue_inspection(request.user, upload)
        except Exception:
            logger.exception("Could not start backup inspection")
            messages.error(
                request, _("Could not start the inspection. Check the server logs.")
            )
        else:
            messages.info(request, _("Backup inspection started."))
    return _render_backup_index(request)


@never_cache
def backup_restore(request, job_id):
    _require_superuser(request)
    if request.method not in ("GET", "POST"):
        return HttpResponseNotAllowed(["GET", "POST"])
    try:
        inspection = inspection_for_restore(job_id)
    except (ValueError, FileNotFoundError):
        raise Http404("Inspected backup is not available")
    if request.method == "POST":
        if request.POST.get("confirm") != "replace":
            messages.error(request, _("Confirm that existing data will be replaced."))
        else:
            session_key = request.COOKIES.get(settings.SESSION_COOKIE_NAME)
            if not session_key:
                raise PermissionDenied
            try:
                restore_id = queue_restore(request.user, job_id)
            except Exception:
                logger.exception("Could not start restore")
                messages.error(
                    request, _("Could not start the restore. Check the server logs.")
                )
            else:
                token = signing.dumps(
                    {
                        "id": restore_id,
                        "session": hashlib.sha256(session_key.encode()).hexdigest(),
                    },
                    salt="backup-restore-status",
                )
                messages.info(
                    request, _("Restore started. You will need to sign in again.")
                )
                return _render_backup_index(
                    request, restore_status={"id": restore_id, "token": token}
                )
    return render(
        request,
        "admin/backup_restore.html",
        {
            **admin.site.each_context(request),
            "title": _("Confirm restore"),
            "inspection": inspection["inspection"],
        },
    )


@require_POST
@never_cache
def backup_discard(request, job_id):
    _require_superuser(request)
    try:
        discard_inspection(job_id)
    except (ValueError, FileNotFoundError) as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, _("Uploaded backup discarded."))
    return redirect("backup-admin")


@require_GET
@never_cache
def backup_status(request):
    _require_superuser(request)
    return _status_response(request)


def _status_response(request):
    job_id = request.GET.get("id", "")
    if not JOB_ID.fullmatch(job_id):
        return _status_json({"error": "Backup job not found"}, status=404)
    configured_directory("BACKUP_COORDINATION_DIR")
    try:
        job = get_job(job_id)
    except FileNotFoundError:
        return _status_json({"error": "Backup job not found"}, status=404)
    result = {"status": job["status"]}
    archive = job.get("archive")
    if (
        job.get("kind") == "backup"
        and job["status"] == "succeeded"
        and archive
        and archive in list_archives()
    ):
        result["archive"] = archive
        result["download_url"] = reverse("backup-download", args=[archive])
    return _status_json(result)


def _status_json(data, *, status=200):
    response = JsonResponse(data, status=status)
    response["Cache-Control"] = "no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response


def maintenance_status(request):
    if settings.SESSION_ENGINE != "django.contrib.sessions.backends.db":
        return _status_json({"error": "Unsupported session backend"}, status=503)
    session_key = request.COOKIES.get(settings.SESSION_COOKIE_NAME)
    session = Session.objects.filter(
        session_key=session_key, expire_date__gt=timezone.now()
    ).first()
    data = SessionStore().decode(session.session_data) if session else {}
    if data.get(BACKEND_SESSION_KEY) not in settings.AUTHENTICATION_BACKENDS:
        return _status_json({"error": "Forbidden"}, status=403)
    try:
        user = (
            get_user_model()._default_manager.filter(pk=data.get(SESSION_KEY)).first()
        )
    except (TypeError, ValueError):
        user = None
    session_hash = data.get(HASH_SESSION_KEY, "")
    if (
        not user
        or not user.is_active
        or not user.is_staff
        or not user.is_superuser
        or not session_hash
        or not any(
            constant_time_compare(session_hash, candidate)
            for candidate in (
                user.get_session_auth_hash(),
                *user.get_session_auth_fallback_hash(),
            )
        )
    ):
        return _status_json({"error": "Forbidden"}, status=403)
    return _status_response(request)


def restore_status(request):
    token = request.headers.get("X-Backup-Status-Token", "")
    session_key = request.COOKIES.get(settings.SESSION_COOKIE_NAME, "")
    try:
        payload = signing.loads(token, salt="backup-restore-status", max_age=24 * 3600)
    except signing.BadSignature:
        return _status_json({"error": "Forbidden"}, status=403)
    if (
        not isinstance(payload, dict)
        or payload.get("id") != request.GET.get("id")
        or not session_key
        or not isinstance(payload.get("session"), str)
        or not constant_time_compare(
            payload["session"], hashlib.sha256(session_key.encode()).hexdigest()
        )
    ):
        return _status_json({"error": "Forbidden"}, status=403)
    try:
        job = get_job(payload["id"])
    except (ValueError, FileNotFoundError):
        return _status_json({"error": "Backup job not found"}, status=404)
    if job.get("kind") != "restore":
        return _status_json({"error": "Forbidden"}, status=403)
    return _status_json({"status": job["status"]})


@require_GET
@never_cache
def backup_download(request, filename):
    _require_superuser(request)
    if not ARCHIVE_NAME.fullmatch(filename):
        raise Http404
    directory = configured_directory("BACKUP_DIRECTORY")
    try:
        fd = os.open(directory / filename, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError as exc:
        if exc.errno in (errno.ENOENT, errno.ELOOP):
            raise Http404 from exc
        raise
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise Http404
    return FileResponse(os.fdopen(fd, "rb"), as_attachment=True, filename=filename)
