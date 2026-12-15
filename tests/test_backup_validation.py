import pytest
from django.test import override_settings

from wine_cellar.backup import maintenance, service, tasks
from wine_cellar.backup.maintenance import (
    MaintenanceActive,
    MaintenanceStateError,
    maintenance_operation,
    recover_interrupted_operation,
    resume_interrupted_restore,
    wait_for_application_write,
)
from wine_cellar.backup.service import BackupConfigurationError

OPERATION_ID = "a" * 32


def test_restore_generation_must_be_valid(tmp_path):
    (tmp_path / maintenance.GENERATION_NAME).write_text("not-a-generation")
    with pytest.raises(MaintenanceStateError, match="restore generation"):
        maintenance.get_restore_generation(tmp_path)


@pytest.mark.parametrize(
    "content, message",
    [
        ("x" * 5000, "too large"),
        ('{"id": "a"}', "Invalid maintenance state"),
    ],
)
def test_maintenance_state_validation(tmp_path, content, message):
    (tmp_path / maintenance.STATE_NAME).write_text(content)
    with pytest.raises(MaintenanceStateError, match=message):
        maintenance.get_maintenance_state(tmp_path)


def test_maintenance_arguments_are_validated(tmp_path):
    with pytest.raises(ValueError, match="Poll interval"):
        with wait_for_application_write(tmp_path, poll_interval=0):
            pass
    with pytest.raises(ValueError, match="Operation must be"):
        with maintenance_operation(tmp_path, "other"):
            pass
    with pytest.raises(ValueError, match="Timeout"):
        with maintenance_operation(tmp_path, "backup", timeout=-1):
            pass
    with pytest.raises(ValueError, match="operation ID"):
        with maintenance_operation(tmp_path, "backup", operation_id="short"):
            pass


def test_new_operation_refuses_existing_state(tmp_path):
    with pytest.raises(RuntimeError):
        with maintenance_operation(tmp_path, "restore", operation_id=OPERATION_ID):
            raise RuntimeError

    with pytest.raises(MaintenanceActive, match="requires recovery"):
        with maintenance_operation(tmp_path, "backup"):
            pass


def test_recovery_checks_operation_kind_and_id(tmp_path):
    with pytest.raises(RuntimeError):
        with maintenance_operation(tmp_path, "restore", operation_id=OPERATION_ID):
            raise RuntimeError

    with pytest.raises(MaintenanceStateError, match="not clearing"):
        recover_interrupted_operation(tmp_path, OPERATION_ID)
    with pytest.raises(MaintenanceStateError, match="does not match"):
        with resume_interrupted_restore(tmp_path, "b" * 32):
            pass


def test_recovery_reports_active_writers(tmp_path, monkeypatch):
    with pytest.raises(RuntimeError):
        with maintenance_operation(tmp_path, "restore", operation_id=OPERATION_ID):
            raise RuntimeError

    real_lock = maintenance._lock

    def lock(path, mode, *, blocking=True):
        if path.name == maintenance.WRITERS_NAME:
            raise BlockingIOError
        return real_lock(path, mode, blocking=blocking)

    monkeypatch.setattr(maintenance, "_lock", lock)
    with pytest.raises(MaintenanceActive, match="write is active"):
        with resume_interrupted_restore(tmp_path, OPERATION_ID):
            pass


def test_backup_directory_settings_are_validated(tmp_path):
    with override_settings(BACKUP_DIRECTORY=""):
        with pytest.raises(BackupConfigurationError, match="must be configured"):
            service.configured_directory("BACKUP_DIRECTORY")
    with override_settings(BACKUP_DIRECTORY="relative"):
        with pytest.raises(BackupConfigurationError, match="absolute"):
            service.configured_directory("BACKUP_DIRECTORY")
    file_path = tmp_path / "file"
    file_path.write_text("")
    with override_settings(BACKUP_DIRECTORY=str(file_path)):
        with pytest.raises(BackupConfigurationError, match="must be a directory"):
            service.configured_directory("BACKUP_DIRECTORY")


def test_media_root_must_not_be_filesystem_root(tmp_path):
    with override_settings(
        BACKUP_DIRECTORY=str(tmp_path),
        BACKUP_COORDINATION_DIR=str(tmp_path),
        MEDIA_ROOT="/",
        STATIC_ROOT=str(tmp_path / "static"),
    ):
        with pytest.raises(BackupConfigurationError, match="non-root"):
            service.backup_directories()


@pytest.mark.django_db
def test_queued_backup_is_rejected_after_restore(tmp_path):
    media = tmp_path / "media"
    media.mkdir()
    with override_settings(
        BACKUP_DIRECTORY=str(tmp_path),
        BACKUP_COORDINATION_DIR=str(tmp_path),
        MEDIA_ROOT=media,
        STATIC_ROOT=str(tmp_path / "static"),
    ):
        with pytest.raises(BackupConfigurationError, match="before a restore"):
            service.create_backup(expected_generation="b" * 32)


def test_task_publishing_without_coordination_is_unchanged():
    headers = {}
    with override_settings(BACKUP_COORDINATION_DIR=""):
        tasks.attach_restore_generation(headers=headers)
        tasks.attach_restore_generation(headers=None)
    assert headers == {}


def test_published_tasks_carry_the_restore_generation(tmp_path):
    headers = {}
    with override_settings(BACKUP_COORDINATION_DIR=str(tmp_path)):
        tasks.attach_restore_generation(headers=headers)
    assert headers[tasks.GENERATION_HEADER] == maintenance.INITIAL_GENERATION


def test_thumbnail_signal_skips_raw_loads_and_survives_failures():
    from unittest.mock import Mock, patch

    from wine_cellar.apps.wine import signals

    image = Mock(image="photo.jpg", thumbnail=None, pk=1)
    with patch.object(signals, "make_thumbnail") as make:
        signals.generate_thumbnail(None, image, raw=True)
        make.assert_not_called()

    with patch.object(signals, "make_thumbnail", side_effect=OSError("bad image")):
        signals.generate_thumbnail(None, image)
