import os
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.db import DEFAULT_DB_ALIAS, connections
from django.db.migrations.executor import MigrationExecutor

from wine_cellar import __version__
from wine_cellar.backup.archive import create_archive, validate_archive
from wine_cellar.backup.maintenance import get_restore_generation, maintenance_operation


class BackupConfigurationError(ValueError):
    pass


def current_migrations():
    connection = connections[DEFAULT_DB_ALIAS]
    executor = MigrationExecutor(connection)
    executor.loader.check_consistent_history(connection)
    if executor.migration_plan(executor.loader.graph.leaf_nodes()):
        raise BackupConfigurationError(
            "Database has unapplied migrations; apply them before backup or inspection"
        )
    return sorted(f"{app}.{name}" for app, name in executor.loader.applied_migrations)


def inspect_backup(source):
    """Validate an archive and check its version and migrations without restoring."""
    manifest = validate_archive(source)
    migrations = current_migrations()
    issues = []
    if manifest.application_version != __version__:
        issues.append("version")
    if sorted(manifest.migrations) != migrations:
        issues.append("migrations")
    return manifest, issues


def configured_directory(setting_name):
    value = getattr(settings, setting_name)
    if not value:
        raise BackupConfigurationError(f"{setting_name} must be configured")
    path = Path(value)
    if not path.is_absolute():
        raise BackupConfigurationError(f"{setting_name} must be an absolute path")
    path = path.resolve(strict=True)
    if not path.is_dir():
        raise BackupConfigurationError(f"{setting_name} must be a directory: {path}")
    return path


def backup_directories():
    backup_dir = configured_directory("BACKUP_DIRECTORY")
    coordination_dir = configured_directory("BACKUP_COORDINATION_DIR")
    media_dir = Path(settings.MEDIA_ROOT).resolve(strict=True)
    static_dir = Path(settings.STATIC_ROOT).resolve()
    if not media_dir.is_dir() or media_dir == Path(media_dir.anchor):
        raise BackupConfigurationError("Media root must be a non-root directory")
    for path in (backup_dir, coordination_dir):
        if path.is_relative_to(media_dir) or path.is_relative_to(static_dir):
            raise BackupConfigurationError(
                "Backup and coordination directories must be outside media and static"
            )
    return backup_dir, coordination_dir, media_dir


def create_backup_locked(backup_dir, media_dir):
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    destination = backup_dir / f"wine-cellar-{timestamp}-{uuid.uuid4().hex[:12]}.zip"
    migrations = current_migrations()
    with tempfile.TemporaryDirectory(prefix=".backup-work-", dir=backup_dir) as work:
        fixture = Path(work) / "database.json"
        fd = os.open(fixture, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            call_command(
                "dumpdata",
                format="json",
                use_base_manager=True,
                exclude=["sessions.session"],
                verbosity=0,
                stdout=output,
            )
        create_archive(destination, fixture, media_dir, __version__, migrations)
    return destination


def create_backup(*, timeout=120, expected_generation=None):
    """Create a portable backup while coordinated application writes are paused."""
    backup_dir, coordination_dir, media_dir = backup_directories()
    with maintenance_operation(coordination_dir, "backup", timeout=timeout):
        if (
            expected_generation is not None
            and expected_generation != get_restore_generation(coordination_dir)
        ):
            raise BackupConfigurationError("Backup was queued before a restore")
        return create_backup_locked(backup_dir, media_dir)
