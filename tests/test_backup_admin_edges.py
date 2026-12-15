from unittest.mock import patch

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse

from wine_cellar.apps.wine.tasks import (
    create_backup_task,
    inspect_backup_task,
    restore_backup_task,
)
from wine_cellar.backup import jobs


@pytest.fixture
def backup_settings(tmp_path):
    backups = tmp_path / "backups"
    media = tmp_path / "media"
    static = tmp_path / "static"
    for path in (backups, media, static):
        path.mkdir()
    with override_settings(
        BACKUP_DIRECTORY=str(backups),
        BACKUP_COORDINATION_DIR=str(backups),
        MEDIA_ROOT=media,
        STATIC_ROOT=static,
        CELERY_TASK_ALWAYS_EAGER=False,
    ):
        yield backups


@pytest.fixture
def admin_client(client, django_user_model):
    user = django_user_model.objects.create_superuser("admin", "a@example.invalid", "x")
    client.force_login(user)
    return client, user


def test_job_ids_are_validated(backup_settings):
    for function in (
        jobs._paths,
        jobs._inspection_path,
        jobs.run_backup,
        jobs.run_inspection,
    ):
        with pytest.raises(ValueError, match="Invalid backup job ID"):
            function("../escape")


def test_job_storage_must_be_a_directory(backup_settings):
    (backup_settings / "jobs").write_text("not a directory")
    with pytest.raises(OSError):
        jobs._directory()


@pytest.mark.django_db
def test_started_jobs_are_not_run_again(admin_client, backup_settings):
    _, user = admin_client
    with patch.object(create_backup_task, "delay") as delay:
        jobs.queue_backup(user)
    job_id = delay.call_args.args[0]
    path, _ = jobs._paths(job_id)
    job = jobs._load(path)
    jobs._save(path, {**job, "status": "succeeded"})

    with patch.object(jobs, "create_backup") as create:
        jobs.run_backup(job_id)
    create.assert_not_called()

    jobs.run_inspection(job_id)
    assert jobs._load(path)["status"] == "succeeded"

    with patch("wine_cellar.backup.restore.restore_backup") as restore:
        jobs.run_restore(job_id)
    restore.assert_not_called()


@pytest.mark.django_db
def test_unexpected_inspection_error_is_reported_generically(
    admin_client, backup_settings
):
    client, _ = admin_client
    with patch.object(inspect_backup_task, "delay") as delay:
        client.post(
            reverse("backup-inspect"),
            {"archive": SimpleUploadedFile("up.zip", b"private")},
        )
    job_id = delay.call_args.args[0]
    with patch.object(jobs, "inspect_backup", side_effect=RuntimeError("secret")):
        jobs.run_inspection(job_id)
    job = jobs.get_job(job_id)
    assert job["status"] == "failed"
    assert "secret" not in job["error"]
    assert not jobs._inspection_path(job_id).exists()


@pytest.mark.django_db
def test_failed_restore_job_is_recorded(admin_client, backup_settings):
    _, user = admin_client
    with patch.object(restore_backup_task, "delay") as delay:
        job_id = jobs._queue_job(
            user, restore_backup_task, kind="restore", inspection_id="a" * 32
        )
    assert delay.call_args.args[0] == job_id
    with patch(
        "wine_cellar.backup.restore.restore_backup", side_effect=OSError("disk")
    ):
        with pytest.raises(OSError):
            jobs.run_restore(job_id)
    job = jobs.get_job(job_id)
    assert job["status"] == "failed"
    assert "disk" not in job["error"]


@pytest.mark.django_db
def test_admin_pages_handle_unusable_storage_and_bad_requests(
    admin_client, backup_settings
):
    client, _ = admin_client
    with patch(
        "wine_cellar.backup.admin_views.list_jobs", side_effect=OSError("unavailable")
    ):
        response = client.get(reverse("backup-admin"))
    assert b"Backup storage is unavailable" in response.content

    with patch(
        "wine_cellar.backup.admin_views.queue_backup", side_effect=OSError("broker")
    ):
        response = client.post(reverse("backup-admin"))
    assert b"Could not start the backup" in response.content

    assert client.put(reverse("backup-admin")).status_code == 405
    response = client.post(reverse("backup-inspect"), {})
    assert b"Select a backup ZIP file." in response.content
    assert client.get(reverse("backup-restore", args=["a" * 32])).status_code == 404
    assert client.get(reverse("backup-status") + "?id=" + "a" * 32).status_code == 404
    assert client.get(reverse("backup-status") + "?id=bad").status_code == 404


@pytest.mark.django_db
def test_upload_size_and_restore_queue_failures(admin_client, backup_settings):
    client, _ = admin_client
    with patch("wine_cellar.backup.admin_views.MAX_UPLOAD_SIZE", 1):
        response = client.post(
            reverse("backup-inspect"),
            {"archive": SimpleUploadedFile("up.zip", b"too large")},
        )
    assert b"exceeds the size limit" in response.content

    with patch.object(inspect_backup_task, "delay") as delay:
        client.post(
            reverse("backup-inspect"),
            {"archive": SimpleUploadedFile("up.zip", b"private")},
        )
    job_id = delay.call_args.args[0]
    path, _lock = jobs._paths(job_id)
    jobs._save(
        path,
        {**jobs._load(path), "status": "succeeded", "inspection": {"issues": []}},
    )
    url = reverse("backup-restore", args=[job_id])
    with patch(
        "wine_cellar.backup.admin_views.queue_restore", side_effect=OSError("down")
    ):
        response = client.post(url, {"confirm": "replace"})
    assert b"Could not start the restore" in response.content


@pytest.mark.django_db
def test_status_endpoints_reject_unknown_jobs(admin_client, backup_settings):
    client, _ = admin_client
    with patch("wine_cellar.backup.admin_views.get_job", side_effect=FileNotFoundError):
        response = client.get(reverse("backup-status") + "?id=" + "a" * 32)
    assert response.status_code == 404


@pytest.mark.django_db
def test_restore_status_token_must_match_a_restore_job(
    admin_client, backup_settings, rf
):
    from django.core import signing

    from wine_cellar.backup.admin_views import restore_status

    client, user = admin_client
    with patch.object(create_backup_task, "delay") as delay:
        jobs.queue_backup(user)
    job_id = delay.call_args.args[0]
    session_key = client.cookies["sessionid"].value

    def request(job):
        import hashlib

        token = signing.dumps(
            {"id": job, "session": hashlib.sha256(session_key.encode()).hexdigest()},
            salt="backup-restore-status",
        )
        req = rf.get(
            reverse("backup-status"), {"id": job}, HTTP_X_BACKUP_STATUS_TOKEN=token
        )
        req.COOKIES["sessionid"] = session_key
        return req

    assert restore_status(request(job_id)).status_code == 403
    assert restore_status(request("f" * 32)).status_code == 404


def test_download_rejects_missing_and_non_regular_files(admin_client, backup_settings):
    client, _ = admin_client
    name = "wine-cellar-20261211T120000Z-012345abcdef.zip"
    assert client.get(reverse("backup-download", args=[name])).status_code == 404
    (backup_settings / name).mkdir()
    assert client.get(reverse("backup-download", args=[name])).status_code == 404
    assert client.get(reverse("backup-download", args=["bad name"])).status_code == 404
