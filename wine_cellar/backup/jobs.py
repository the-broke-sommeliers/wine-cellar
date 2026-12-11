import fcntl
import json
import logging
import os
import re
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

from django.conf import settings

from wine_cellar import __version__
from wine_cellar.backup.archive import InvalidBackup
from wine_cellar.backup.maintenance import (
    INITIAL_GENERATION,
    _lock,
    _sync_directory,
    application_write_scope,
    get_restore_generation,
    wait_for_application_write,
)
from wine_cellar.backup.service import (
    BackupConfigurationError,
    configured_directory,
    create_backup,
    inspect_backup,
)

logger = logging.getLogger(__name__)
JOB_ID = re.compile(r"^[0-9a-f]{32}$")
ARCHIVE_NAME = re.compile(r"^wine-cellar-\d{8}T\d{6}Z-[0-9a-f]{12}\.zip$")


def _now():
    return datetime.now(timezone.utc).isoformat()


def _directory():
    directory = configured_directory("BACKUP_COORDINATION_DIR") / "jobs"
    directory.mkdir(mode=0o700, exist_ok=True)
    if not directory.is_dir():
        raise ValueError("Backup job storage is not a directory")
    return directory


def _paths(job_id):
    if not JOB_ID.fullmatch(job_id):
        raise ValueError("Invalid backup job ID")
    directory = _directory()
    return directory / f"{job_id}.json", directory / f"{job_id}.lock"


def _save(path, job):
    fd, temporary = tempfile.mkstemp(prefix=".job-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            json.dump(job, output)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
        _sync_directory(path.parent)
    finally:
        Path(temporary).unlink(missing_ok=True)


def _load(path):
    with path.open(encoding="utf-8") as source:
        return json.load(source)


def _queue_job(user, task, *, kind, upload=None, inspection_id=None):
    if getattr(settings, "CELERY_TASK_ALWAYS_EAGER", False):
        raise ValueError("Admin backup operations require a separate Celery worker")
    job_id = uuid.uuid4().hex
    path, lock = _paths(job_id)
    job = {
        "id": job_id,
        "kind": kind,
        "generation": get_restore_generation(
            configured_directory("BACKUP_COORDINATION_DIR")
        ),
        "user_id": str(user.pk),
        "username": user.get_username(),
        "created_at": _now(),
        "updated_at": _now(),
        "status": "queued",
        "archive": None,
    }
    if inspection_id is not None:
        job["inspection_id"] = inspection_id
    with _lock(lock, fcntl.LOCK_EX):
        staged = None
        try:
            if upload is not None:
                target = _inspection_path(job_id)
                upload.file.flush()
                os.fsync(upload.file.fileno())
                os.link(upload.file.name, target)
                staged = target
                _sync_directory(staged.parent)
            _save(path, job)
            task.delay(job_id)
        except Exception:
            try:
                job.update(status="failed", updated_at=_now())
                _save(path, job)
            finally:
                if staged is not None:
                    staged.unlink(missing_ok=True)
            logger.exception("Could not queue backup job %s", job_id)
            raise
    return job_id


def queue_backup(user):
    from wine_cellar.apps.wine.tasks import create_backup_task

    return _queue_job(user, create_backup_task, kind="backup")


def _inspection_path(job_id):
    if not JOB_ID.fullmatch(job_id):
        raise ValueError("Invalid backup job ID")
    return configured_directory("BACKUP_DIRECTORY") / f".inspection-{job_id}.zip"


def queue_inspection(user, upload):
    from wine_cellar.apps.wine.tasks import inspect_backup_task

    return _queue_job(user, inspect_backup_task, kind="inspection", upload=upload)


def inspection_for_restore(job_id):
    job = get_job(job_id)
    if (
        job.get("kind") != "inspection"
        or job["status"] != "succeeded"
        or job.get("inspection", {}).get("issues")
        or _inspection_path(job_id).is_symlink()
        or not _inspection_path(job_id).is_file()
    ):
        raise ValueError("A successfully inspected, matching backup is required")
    return job


def queue_restore(user, inspection_id):
    from wine_cellar.apps.wine.tasks import restore_backup_task

    _, inspection_lock = _paths(inspection_id)
    with _lock(inspection_lock, fcntl.LOCK_EX):
        inspection_for_restore(inspection_id)
        return _queue_job(
            user, restore_backup_task, kind="restore", inspection_id=inspection_id
        )


def discard_inspection(inspection_id):
    path, lock = _paths(inspection_id)
    with _lock(lock, fcntl.LOCK_EX):
        inspection_for_restore(inspection_id)
        if any(
            job.get("kind") == "restore"
            and job.get("inspection_id") == inspection_id
            and job["status"] in ("queued", "running")
            for job in list_jobs()
        ):
            raise ValueError("A restore using this upload is still active")
        staged = _inspection_path(inspection_id)
        staged.unlink()
        _sync_directory(staged.parent)
        job = _load(path)
        job["discarded_at"] = _now()
        _save(path, job)


def run_backup(job_id):
    path, lock = _paths(job_id)
    with _lock(lock, fcntl.LOCK_EX):
        job = _load(path)
        if job["status"] != "queued":
            return
        job.update(status="running", updated_at=_now())
        _save(path, job)
        try:
            archive = create_backup(
                expected_generation=job.get("generation", INITIAL_GENERATION)
            )
        except Exception:
            job.update(status="failed", updated_at=_now())
            _save(path, job)
            logger.exception("Backup job %s failed", job_id)
            raise
        job.update(status="succeeded", archive=archive.name, updated_at=_now())
        _save(path, job)


def run_inspection(job_id):
    path, lock = _paths(job_id)
    staged = _inspection_path(job_id)
    coordination_dir = configured_directory("BACKUP_COORDINATION_DIR")
    with (
        wait_for_application_write(coordination_dir),
        application_write_scope(coordination_dir),
        _lock(lock, fcntl.LOCK_EX),
    ):
        job = _load(path)
        if job["status"] != "queued":
            return
        if job.get("generation", INITIAL_GENERATION) != get_restore_generation(
            coordination_dir
        ):
            job.update(status="cancelled", updated_at=_now())
            _save(path, job)
            staged.unlink(missing_ok=True)
            _sync_directory(staged.parent)
            return
        job.update(status="running", updated_at=_now())
        _save(path, job)
        keep_upload = False
        try:
            with staged.open("rb") as source:
                manifest, issues = inspect_backup(source)
            job.update(
                status="succeeded",
                updated_at=_now(),
                inspection={
                    "created_at": manifest.created_at,
                    "application_version": manifest.application_version,
                    "current_version": __version__,
                    "issues": issues,
                },
            )
            keep_upload = not issues
        except (InvalidBackup, BackupConfigurationError) as exc:
            job.update(status="failed", updated_at=_now(), error=str(exc))
        except Exception:
            job.update(
                status="failed",
                updated_at=_now(),
                error="Inspection failed. Check the server logs.",
            )
            logger.exception("Backup inspection %s failed", job_id)
        finally:
            if not keep_upload:
                staged.unlink(missing_ok=True)
                _sync_directory(staged.parent)
        _save(path, job)


def run_restore(job_id):
    from wine_cellar.backup.restore import restore_backup

    path, lock = _paths(job_id)
    with _lock(lock, fcntl.LOCK_EX):
        job = _load(path)
        if job["status"] != "queued":
            return
        job.update(status="running", updated_at=_now())
        _save(path, job)
        try:
            recovery = restore_backup(
                _inspection_path(job["inspection_id"]),
                expected_generation=job["generation"],
            )
        except Exception:
            job.update(
                status="failed",
                updated_at=_now(),
                error="Restore failed. Check the server logs and maintenance status.",
            )
            _save(path, job)
            logger.exception("Restore job %s failed", job_id)
            raise
        job.update(status="succeeded", updated_at=_now(), recovery=recovery.name)
        _save(path, job)
        staged = _inspection_path(job["inspection_id"])
        staged.unlink(missing_ok=True)
        _sync_directory(staged.parent)


def get_job(job_id):
    path, lock = _paths(job_id)
    job = _load(path)
    if job["status"] == "running":
        try:
            with _lock(lock, fcntl.LOCK_EX, blocking=False):
                job = _load(path)
                if job["status"] == "running":
                    job["status"] = "interrupted"
        except BlockingIOError:
            pass
    return job


def list_jobs():
    directory = _directory()
    jobs = [
        get_job(path.stem)
        for path in directory.glob("*.json")
        if JOB_ID.fullmatch(path.stem)
    ]
    for job in jobs:
        if (
            job.get("kind") == "inspection"
            and job["status"] == "succeeded"
            and not job.get("inspection", {}).get("issues")
        ):
            staged = _inspection_path(job["id"])
            job["can_restore"] = staged.is_file() and not staged.is_symlink()
    return sorted(jobs, key=lambda job: job["created_at"], reverse=True)


def list_archives():
    directory = configured_directory("BACKUP_DIRECTORY")
    return sorted(
        (
            path.name
            for path in directory.iterdir()
            if ARCHIVE_NAME.fullmatch(path.name)
            and not path.is_symlink()
            and path.is_file()
        ),
        reverse=True,
    )
