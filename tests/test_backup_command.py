import io
import json
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock
from zipfile import ZipFile

import pytest
from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connections
from django.test import override_settings
from django.utils import timezone

from wine_cellar import __version__
from wine_cellar.backup import service
from wine_cellar.backup.archive import validate_archive
from wine_cellar.backup.maintenance import (
    MaintenanceActive,
    application_write,
    get_maintenance_state,
    maintenance_operation,
)


@pytest.fixture
def backup_settings(tmp_path):
    backups = tmp_path / "backups"
    media = tmp_path / "media"
    static = tmp_path / "static"
    backups.mkdir()
    media.mkdir()
    static.mkdir()
    with override_settings(
        BACKUP_DIRECTORY=str(backups),
        BACKUP_COORDINATION_DIR=str(backups),
        MEDIA_ROOT=media,
        STATIC_ROOT=static,
    ):
        yield backups, media


@pytest.mark.django_db(transaction=True)
def test_backup_command_exports_database_media_and_version(backup_settings):
    backups, media = backup_settings
    user = get_user_model().objects.create_user(username="backup-user", password="test")
    Session.objects.create(
        session_key="session-to-exclude",
        session_data="not-a-backup",
        expire_date=timezone.now(),
    )
    (media / "label.jpg").write_bytes(b"uploaded image")

    output = io.StringIO()
    call_command("backup", "create", stdout=output)
    paths = list(backups.glob("*.zip"))
    assert len(paths) == 1
    assert output.getvalue().strip() == str(paths[0])
    manifest = validate_archive(paths[0])
    assert manifest.application_version == __version__
    assert "auth.0001_initial" in manifest.migrations
    with ZipFile(paths[0]) as archive:
        records = json.loads(archive.read("database.json"))
        assert any(
            item["model"] == "auth.user" and item["pk"] == user.pk for item in records
        )
        assert not any(item["model"] == "sessions.session" for item in records)
        assert archive.read("media/label.jpg") == b"uploaded image"
    assert get_maintenance_state(backups) is None
    assert not list(backups.glob(".backup-work-*"))


def test_backup_command_requires_safe_storage(backup_settings):
    backups, media = backup_settings
    with override_settings(BACKUP_COORDINATION_DIR=""):
        with pytest.raises(CommandError, match="BACKUP_COORDINATION_DIR"):
            call_command("backup", "create")
    with override_settings(BACKUP_DIRECTORY=str(media)):
        with pytest.raises(CommandError, match="outside media and static"):
            call_command("backup", "create")
    with pytest.raises(CommandError, match="finite and nonnegative"):
        call_command("backup", "create", timeout=-1)
    with pytest.raises(CommandError, match="finite and nonnegative"):
        call_command("backup", "create", timeout=float("nan"))
    assert not list(backups.glob("*.zip"))


def test_backup_refuses_unapplied_migrations(backup_settings, monkeypatch):
    backups, _ = backup_settings
    executor = Mock()
    executor.migration_plan.return_value = [("wine", "pending")]
    monkeypatch.setattr(service, "MigrationExecutor", lambda connection: executor)
    with pytest.raises(CommandError, match="unapplied migrations"):
        call_command("backup", "create")
    assert get_maintenance_state(backups) is None
    assert not list(backups.glob("*.zip"))
    assert not list(backups.glob(".backup-work-*"))


@pytest.mark.parametrize("operation", ["backup", "restore"])
def test_recover_only_clears_interrupted_backup(backup_settings, operation):
    backups, _ = backup_settings
    script = """
import os
import sys
from wine_cellar.backup.maintenance import maintenance_operation
with maintenance_operation(sys.argv[1], sys.argv[2]):
    os._exit(0)
"""
    subprocess.run(
        [sys.executable, "-c", script, str(backups), operation], check=True, timeout=5
    )
    output = io.StringIO()
    call_command("backup", "status", stdout=output)
    state = json.loads(output.getvalue())
    assert state["operation"] == operation
    if operation == "restore":
        with pytest.raises(CommandError, match="Restore recovery requires --yes"):
            call_command("backup", "recover", operation_id=state["id"])
        assert get_maintenance_state(backups) == state
        return
    with pytest.raises(CommandError, match="does not match"):
        call_command("backup", "recover", operation_id="incorrect")
    call_command("backup", "recover", operation_id=state["id"], stdout=io.StringIO())
    assert get_maintenance_state(backups) is None


@pytest.mark.django_db(transaction=True)
def test_backup_failure_resumes_writes_and_removes_temporary_data(
    backup_settings, monkeypatch
):
    backups, _ = backup_settings

    def fail(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(service, "create_archive", fail)
    with pytest.raises(CommandError, match="disk full"):
        call_command("backup", "create")
    assert get_maintenance_state(backups) is None
    assert not list(backups.glob("*.zip"))
    assert not list(backups.glob(".backup-work-*"))
    with application_write(backups):
        pass


@pytest.mark.django_db(transaction=True)
def test_backup_blocks_writes_until_archive_is_complete(backup_settings, monkeypatch):
    backups, _ = backup_settings
    started = threading.Event()
    release = threading.Event()
    original = service.create_archive

    def pause(*args, **kwargs):
        started.set()
        assert release.wait(10)
        return original(*args, **kwargs)

    monkeypatch.setattr(service, "create_archive", pause)

    def run_backup():
        try:
            return service.create_backup()
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(run_backup)
        try:
            assert started.wait(10)
            with pytest.raises(MaintenanceActive):
                with application_write(backups):
                    pytest.fail("A write started during backup")
        finally:
            release.set()
        assert future.result(timeout=10).exists()
    assert get_maintenance_state(backups) is None


@pytest.mark.parametrize(
    "args, message",
    [
        (["create", "backup.zip"], "only valid for restore"),
        (["restore", "backup.zip"], "requires an archive and --yes"),
        (["restore", "backup.zip", "--yes", "--operation-id", "x"], "recovery"),
        (["create", "--operation-id", "x"], "recovery"),
        (["status", "--operation-id", "x"], "recovery"),
        (["recover"], "requires --operation-id"),
    ],
)
def test_backup_command_rejects_invalid_arguments(backup_settings, args, message):
    with pytest.raises(CommandError, match=message):
        call_command("backup", *args)


def test_recover_requires_an_interrupted_operation(backup_settings):
    with pytest.raises(CommandError, match="no interrupted"):
        call_command("backup", "recover", "--operation-id", "a" * 32)


def test_restore_recovery_requires_confirmation(backup_settings):
    backups, _ = backup_settings
    operation_id = "a" * 32
    with pytest.raises(RuntimeError):
        with maintenance_operation(backups, "restore", operation_id=operation_id):
            raise RuntimeError
    with pytest.raises(CommandError, match="requires --yes"):
        call_command("backup", "recover", "--operation-id", operation_id)
