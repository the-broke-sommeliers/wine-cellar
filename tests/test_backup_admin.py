import fcntl
import html
import json
import re
from pathlib import Path
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import Client, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from wine_cellar import __version__
from wine_cellar.apps.wine.tasks import (
    create_backup_task,
    inspect_backup_task,
    restore_backup_task,
)
from wine_cellar.backup import jobs
from wine_cellar.backup.archive import create_archive
from wine_cellar.backup.maintenance import (
    _lock,
    advance_restore_generation,
    maintenance_operation,
)
from wine_cellar.backup.service import create_backup, current_migrations
from wine_cellar.backup.tasks import CoordinatedTask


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
def users(db):
    user_model = get_user_model()
    return (
        user_model.objects.create_superuser("admin", "admin@example.invalid", "test"),
        user_model.objects.create_user("staff", is_staff=True),
        user_model.objects.create_user("regular"),
    )


@pytest.mark.django_db(transaction=True)
def test_admin_page_and_actions_require_superuser(client, users, backup_settings):
    admin, staff, regular = users
    filename = "wine-cellar-20261211T120000Z-012345abcdef.zip"
    (backup_settings / filename).write_bytes(b"backup")
    urls = [
        reverse("backup-admin"),
        reverse("backup-status") + "?id=" + "a" * 32,
        reverse("backup-download", args=[filename]),
    ]
    for user in (staff, regular):
        client.force_login(user)
        assert all(client.get(url).status_code in (302, 403) for url in urls)
        assert client.post(reverse("backup-admin")).status_code in (302, 403)
    client.force_login(admin)
    assert b"Manage backups" in client.get(reverse("admin:index")).content
    response = client.get(reverse("backup-download", args=[filename]))
    assert response.status_code == 200
    assert b"".join(response.streaming_content) == b"backup"
    response.close()
    assert (
        client.get(reverse("backup-download", args=["unrelated.zip"])).status_code
        == 404
    )


@pytest.mark.django_db
def test_create_requires_csrf_and_records_initiator(users, backup_settings):
    admin, _, _ = users
    client = Client(enforce_csrf_checks=True)
    client.force_login(admin)
    url = reverse("backup-admin")
    assert client.post(url).status_code == 403
    client.get(url)
    with patch.object(create_backup_task, "delay") as delay:
        response = client.post(
            url, {"csrfmiddlewaretoken": client.cookies["csrftoken"].value}
        )
    assert response.status_code == 200
    delay.assert_called_once()
    job = jobs.get_job(delay.call_args.args[0])
    assert (job["status"], job["username"], job["user_id"]) == (
        "queued",
        "admin",
        str(admin.pk),
    )


@pytest.mark.django_db
def test_backup_worker_records_success_failure_and_interruption(users, backup_settings):
    admin, _, _ = users
    assert not isinstance(create_backup_task, CoordinatedTask)
    with patch.object(create_backup_task, "delay"):
        success = jobs.queue_backup(admin)
        failure = jobs.queue_backup(admin)
        interrupted = jobs.queue_backup(admin)
    with patch.object(jobs, "create_backup", return_value=Path("/tmp/wine.zip")):
        create_backup_task.apply(args=[success], throw=True)
    assert jobs.get_job(success)["status"] == "succeeded"
    with patch.object(jobs, "create_backup", side_effect=OSError("disk full")):
        with pytest.raises(OSError, match="disk full"):
            create_backup_task.apply(args=[failure], throw=True)
    assert jobs.get_job(failure)["status"] == "failed"
    path, lock = jobs._paths(interrupted)
    data = json.loads(path.read_text())
    data["status"] = "running"
    jobs._save(path, data)
    with _lock(lock, fcntl.LOCK_EX):
        assert jobs.get_job(interrupted)["status"] == "running"
    assert jobs.get_job(interrupted)["status"] == "interrupted"


@pytest.mark.django_db(transaction=True)
def test_worker_creates_real_backup(users, backup_settings):
    with patch.object(create_backup_task, "delay"):
        job_id = jobs.queue_backup(users[0])
    create_backup_task.apply(args=[job_id], throw=True)
    job = jobs.get_job(job_id)
    assert job["status"] == "succeeded"
    assert (backup_settings / job["archive"]).is_file()


@pytest.mark.django_db
def test_completed_backup_exposes_download_in_status_and_operation_row(
    client, users, backup_settings
):
    client.force_login(users[0])
    filename = "wine-cellar-20261211T120000Z-012345abcdef.zip"
    archive = backup_settings / filename
    with patch.object(create_backup_task, "delay") as delay:
        response = client.post(reverse("backup-admin"))
    job_id = delay.call_args.args[0]
    status_url = reverse("backup-status") + "?id=" + job_id
    assert response.status_code == 200
    assert client.get(status_url).json() == {"status": "queued"}

    archive.write_bytes(b"backup")
    with patch.object(jobs, "create_backup", return_value=archive):
        create_backup_task.apply(args=[job_id], throw=True)
    download_url = reverse("backup-download", args=[filename])
    assert client.get(status_url).json() == {
        "status": "succeeded",
        "archive": filename,
        "download_url": download_url,
    }
    response = client.get(reverse("backup-admin"))
    assert f'<a href="{download_url}">Download backup</a>' in response.content.decode()

    archive.unlink()
    assert client.get(status_url).json() == {"status": "succeeded"}
    assert (
        "Download backup</a>"
        not in client.get(reverse("backup-admin")).content.decode()
    )


@pytest.mark.django_db
def test_queue_failure_is_audited_and_eager_mode_is_rejected(users, backup_settings):
    with patch.object(create_backup_task, "delay", side_effect=OSError("broker down")):
        with pytest.raises(OSError, match="broker down"):
            jobs.queue_backup(users[0])
    assert jobs.list_jobs()[0]["status"] == "failed"
    with override_settings(CELERY_TASK_ALWAYS_EAGER=True):
        with pytest.raises(ValueError, match="separate Celery worker"):
            jobs.queue_backup(users[0])
    assert len(jobs.list_jobs()) == 1


@pytest.mark.django_db
def test_status_is_read_only_and_superuser_only_during_backup(
    client, users, backup_settings
):
    admin, staff, _ = users
    with patch.object(create_backup_task, "delay"):
        job_id = jobs.queue_backup(admin)
    admin_client = Client()
    admin_client.force_login(admin)
    staff_client = Client()
    staff_client.force_login(staff)
    url = reverse("backup-status") + "?id=" + job_id
    with maintenance_operation(backup_settings, "backup"):
        with CaptureQueriesContext(connection) as queries:
            assert admin_client.get(url).json() == {"status": "queued"}
        assert all(
            query["sql"].lstrip().upper().startswith("SELECT") for query in queries
        )
        response = admin_client.get(reverse("backup-status") + "?id=invalid")
        assert response.status_code == 404
        assert response["Cache-Control"] == "no-store"
        assert staff_client.get(url).status_code == 403
        assert client.get(url).status_code == 403
        assert admin_client.post(url).status_code == 503
        assert admin_client.get(reverse("backup-admin")).status_code == 503
    admin.is_superuser = False
    admin.save()
    with maintenance_operation(backup_settings, "backup"):
        assert admin_client.get(url).status_code == 403
    with maintenance_operation(backup_settings, "restore"):
        assert admin_client.get(url).status_code == 403


@pytest.mark.django_db
def test_download_does_not_follow_symlinks(client, users, backup_settings, tmp_path):
    admin, _, _ = users
    filename = "wine-cellar-20261211T120000Z-012345abcdef.zip"
    target = tmp_path / "private"
    target.write_bytes(b"private")
    (backup_settings / filename).symlink_to(target)
    client.force_login(admin)
    assert client.get(reverse("backup-download", args=[filename])).status_code == 404
    assert filename.encode() not in client.get(reverse("backup-admin")).content


@pytest.mark.django_db
def test_inspect_validates_archive_and_versions_without_changing_data(
    client, users, backup_settings, tmp_path
):
    assert not isinstance(inspect_backup_task, CoordinatedTask)
    database = tmp_path / "database.json"
    database.write_text("[]")
    media = tmp_path / "source-media"
    media.mkdir()
    (media / "image.jpg").write_bytes(b"image")
    archive = tmp_path / "upload.zip"
    create_archive(archive, database, media, __version__, current_migrations())
    client.force_login(users[0])

    def inspect(data, *, retained=False):
        with (
            patch.object(inspect_backup_task, "delay") as delay,
            patch.object(create_backup_task, "delay") as create,
        ):
            response = client.post(
                reverse("backup-inspect"),
                {"archive": SimpleUploadedFile("upload.zip", data)},
            )
        assert response.status_code == 200
        create.assert_not_called()
        job_id = delay.call_args.args[0]
        assert jobs.get_job(job_id)["status"] == "queued"
        assert jobs._inspection_path(job_id).stat().st_mode & 0o777 == 0o600
        inspect_backup_task.apply(args=[job_id], throw=True)
        assert jobs._inspection_path(job_id).exists() is retained
        return client.get(reverse("backup-admin"))

    response = inspect(archive.read_bytes(), retained=True)
    assert response.status_code == 200
    assert b"The application version and migrations match." in response.content
    assert b"Restore this backup" in response.content
    assert get_user_model().objects.filter(pk=users[0].pk).exists()
    assert not list(backup_settings.glob("wine-cellar-*.zip"))

    other = tmp_path / "other.zip"
    create_archive(other, database, media, "<script>bad</script>", [])
    response = inspect(other.read_bytes())
    assert b"application version does not match" in response.content
    assert b"database migrations do not match" in response.content
    assert b"&lt;script&gt;bad&lt;/script&gt;" in response.content
    assert b"<script>bad</script>" not in response.content

    response = inspect(b"not a zip")
    assert b"Invalid or corrupt ZIP archive" in response.content
    assert b"Restore this backup" in response.content


@pytest.mark.django_db
def test_inspect_requires_superuser_csrf_and_limits_uploads(
    users, backup_settings, monkeypatch
):
    from wine_cellar.backup import admin_views

    url = reverse("backup-inspect")
    staff_client = Client()
    staff_client.force_login(users[1])
    assert (
        staff_client.post(
            url, {"archive": SimpleUploadedFile("test.zip", b"private")}
        ).status_code
        == 403
    )
    assert not list(backup_settings.glob(".inspection-*"))
    client = Client(enforce_csrf_checks=True)
    client.force_login(users[0])
    assert client.post(url).status_code == 403
    assert client.get(url).status_code == 405
    client.get(reverse("backup-admin"))
    monkeypatch.setattr(admin_views, "MAX_UPLOAD_SIZE", 10)
    response = client.post(
        url,
        {
            "csrfmiddlewaretoken": client.cookies["csrftoken"].value,
            "archive": SimpleUploadedFile("large.zip", b"x" * 100),
        },
    )
    assert response.status_code == 200
    assert b"The uploaded backup exceeds the size limit." in response.content
    assert not list(backup_settings.glob("*.zip"))
    assert not list(backup_settings.glob(".inspection-*"))


@pytest.mark.django_db
def test_inspection_queue_failure_removes_staged_upload(client, users, backup_settings):
    client.force_login(users[0])
    with patch.object(inspect_backup_task, "delay", side_effect=OSError("broker down")):
        response = client.post(
            reverse("backup-inspect"),
            {"archive": SimpleUploadedFile("upload.zip", b"private")},
        )
    assert b"Could not start the inspection" in response.content
    assert jobs.list_jobs()[0]["status"] == "failed"
    assert not list(backup_settings.glob(".inspection-*"))


@pytest.mark.django_db
def test_stale_inspection_is_cancelled_and_upload_removed(
    client, users, backup_settings
):
    client.force_login(users[0])
    with patch.object(inspect_backup_task, "delay") as delay:
        client.post(
            reverse("backup-inspect"),
            {"archive": SimpleUploadedFile("upload.zip", b"private")},
        )
    job_id = delay.call_args.args[0]
    advance_restore_generation(backup_settings)
    inspect_backup_task.apply(args=[job_id], throw=True)
    assert jobs.get_job(job_id)["status"] == "cancelled"
    assert not jobs._inspection_path(job_id).exists()


@pytest.mark.django_db
def test_discard_upload_requires_superuser_and_rejects_active_restore(
    client, users, backup_settings, tmp_path
):
    database = tmp_path / "database.json"
    database.write_text("[]")
    media = tmp_path / "source-media"
    media.mkdir()
    archive = tmp_path / "upload.zip"
    create_archive(archive, database, media, __version__, current_migrations())
    client.force_login(users[0])
    with patch.object(inspect_backup_task, "delay") as delay:
        client.post(
            reverse("backup-inspect"),
            {"archive": SimpleUploadedFile("upload.zip", archive.read_bytes())},
        )
    job_id = delay.call_args.args[0]
    inspect_backup_task.apply(args=[job_id], throw=True)
    url = reverse("backup-discard", args=[job_id])
    staff = Client()
    staff.force_login(users[1])
    assert staff.post(url).status_code == 403
    with patch.object(restore_backup_task, "delay"):
        restore_id = jobs.queue_restore(users[0], job_id)
    client.post(url)
    assert jobs._inspection_path(job_id).exists()
    path, _ = jobs._paths(restore_id)
    job = jobs._load(path)
    job["status"] = "failed"
    jobs._save(path, job)
    client.post(url)
    assert not jobs._inspection_path(job_id).exists()


@pytest.mark.django_db(transaction=True)
def test_admin_restore_requires_confirmation_and_restores_backup(
    users, backup_settings, tmp_path
):
    admin, staff, _ = users
    (tmp_path / "media" / "before.txt").write_text("before")
    archive = create_backup()
    get_user_model().objects.create_user("destination-only")
    (tmp_path / "media" / "after.txt").write_text("after")
    client = Client(enforce_csrf_checks=True)
    client.force_login(admin)
    client.get(reverse("backup-admin"))
    with patch.object(inspect_backup_task, "delay") as delay:
        client.post(
            reverse("backup-inspect"),
            {
                "csrfmiddlewaretoken": client.cookies["csrftoken"].value,
                "archive": SimpleUploadedFile("backup.zip", archive.read_bytes()),
            },
        )
    inspection_id = delay.call_args.args[0]
    inspect_backup_task.apply(args=[inspection_id], throw=True)
    url = reverse("backup-restore", args=[inspection_id])
    staff_client = Client()
    staff_client.force_login(staff)
    assert staff_client.get(url).status_code == 403
    assert staff_client.post(url, {"confirm": "replace"}).status_code == 403
    assert client.get(url).status_code == 200
    assert client.post(url, {"confirm": "replace"}).status_code == 403
    with patch.object(restore_backup_task, "delay") as delay:
        response = client.post(
            url, {"csrfmiddlewaretoken": client.cookies["csrftoken"].value}
        )
        assert b"Confirm that existing data will be replaced." in response.content
        delay.assert_not_called()
        response = client.post(
            url,
            {
                "csrfmiddlewaretoken": client.cookies["csrftoken"].value,
                "confirm": "replace",
            },
        )
    restore_id = delay.call_args.args[0]
    match = re.search(rb'data-status-token="([^"]+)"', response.content)
    assert match
    token = html.unescape(match.group(1).decode())
    status_url = reverse("backup-status") + "?id=" + restore_id
    with maintenance_operation(backup_settings, "restore"):
        with CaptureQueriesContext(connection) as queries:
            response = client.get(status_url, HTTP_X_BACKUP_STATUS_TOKEN=token)
        assert response.json() == {"status": "queued"}
        assert not queries
        assert client.get(status_url).status_code == 403
        assert (
            staff_client.get(status_url, HTTP_X_BACKUP_STATUS_TOKEN=token).status_code
            == 403
        )
    restore_backup_task.apply(args=[restore_id], throw=True)
    assert jobs.get_job(restore_id)["status"] == "succeeded"
    assert not get_user_model().objects.filter(username="destination-only").exists()
    assert (tmp_path / "media" / "before.txt").read_text() == "before"
    assert not (tmp_path / "media" / "after.txt").exists()
    assert not jobs._inspection_path(inspection_id).exists()
    assert client.get(status_url, HTTP_X_BACKUP_STATUS_TOKEN=token).json() == {
        "status": "succeeded"
    }
    assert (
        staff_client.get(status_url, HTTP_X_BACKUP_STATUS_TOKEN=token).status_code
        == 403
    )
    assert client.get(reverse("backup-admin")).status_code == 302
