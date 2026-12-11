import hmac
import json
import os
import re
import shutil
import tempfile
import uuid
from contextlib import contextmanager
from pathlib import Path
from zipfile import ZipFile

from django.core import serializers
from django.core.management import call_command
from django.db import connection, transaction

from wine_cellar.backup.archive import DATABASE_NAME, InvalidBackup, _copy_and_hash
from wine_cellar.backup.maintenance import (
    _sync_directory,
    advance_restore_generation,
    get_restore_generation,
    maintenance_operation,
    resume_interrupted_restore,
)
from wine_cellar.backup.service import (
    BackupConfigurationError,
    backup_directories,
    create_backup_locked,
    current_migrations,
    inspect_backup,
)

RECOVERY_NAME = re.compile(r"^wine-cellar-\d{8}T\d{6}Z-[0-9a-f]{12}\.zip$")


@contextmanager
def staged_backup(source, backup_dir):
    with source.open("rb") as input_file:
        manifest, issues = inspect_backup(input_file)
        if issues:
            raise InvalidBackup("Backup version or migrations do not match")
        input_file.seek(0)
        with tempfile.TemporaryDirectory(
            prefix=".restore-work-", dir=backup_dir
        ) as work:
            work = Path(work)
            (work / "media").mkdir()
            with ZipFile(input_file) as archive:
                for name, digest in manifest.files.items():
                    target = work / name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(name) as member, target.open("xb") as output:
                        actual = _copy_and_hash(member, output)
                    if not hmac.compare_digest(actual, digest):
                        raise InvalidBackup(f"Checksum mismatch: {name}")
            try:
                models = set()
                with (work / DATABASE_NAME).open(encoding="utf-8") as fixture:
                    for item in serializers.deserialize(
                        "json", fixture, handle_forward_references=True
                    ):
                        label = item.object._meta.label_lower
                        if label == "sessions.session":
                            raise InvalidBackup("Backup must not contain sessions")
                        models.add(label)
                if "contenttypes.contenttype" not in models:
                    raise InvalidBackup("Backup database is missing system records")
            except serializers.base.DeserializationError as exc:
                raise InvalidBackup("Invalid backup database fixture") from exc
            yield work, manifest


def _journal_path(directory, operation_id):
    if not re.fullmatch(r"[0-9a-f]{32}", operation_id):
        raise ValueError("Invalid restore operation ID")
    return directory / f".restore-{operation_id}.json"


def _write_journal(path, journal):
    fd, temporary = tempfile.mkstemp(prefix=".restore-journal-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            json.dump(journal, output)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
        _sync_directory(path.parent)
    finally:
        Path(temporary).unlink(missing_ok=True)


def _check_media(media_dir):
    device = media_dir.stat().st_dev
    for root, directories, files in os.walk(media_dir, followlinks=False):
        for name in directories + files:
            path = Path(root) / name
            if (
                path.is_symlink()
                or path.lstat().st_dev != device
                or os.path.ismount(path)
            ):
                raise BackupConfigurationError(
                    f"Media contains a symbolic link or nested mount: {path}"
                )


def _load_database(staged):
    call_command("flush", interactive=False, inhibit_post_migrate=True, verbosity=0)
    call_command("loaddata", str(staged / DATABASE_NAME), verbosity=0)
    connection.check_constraints()


def _replace_data(staged, media_dir):
    _check_media(media_dir)
    with transaction.atomic():
        _load_database(staged)
    for path in media_dir.iterdir():
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink()
    shutil.copytree(staged / "media", media_dir, dirs_exist_ok=True)
    for root, _, files in os.walk(media_dir, topdown=False):
        for name in files:
            with (Path(root) / name).open("rb") as file:
                os.fsync(file.fileno())
        _sync_directory(root)


def restore_backup(source, *, timeout=120, expected_generation=None):
    """Replace application data, leaving maintenance active if replacement fails."""
    backup_dir, coordination_dir, media_dir = backup_directories()
    if connection.vendor not in ("sqlite", "postgresql"):
        raise BackupConfigurationError("Restore requires SQLite or PostgreSQL")
    failure = None
    with staged_backup(Path(source), backup_dir) as (staged, manifest):
        operation_id = uuid.uuid4().hex
        journal_path = _journal_path(coordination_dir, operation_id)
        _write_journal(journal_path, {"phase": "preparing", "recovery": None})
        with maintenance_operation(
            coordination_dir, "restore", timeout=timeout, operation_id=operation_id
        ):
            destructive = False
            try:
                if (
                    expected_generation is not None
                    and expected_generation != get_restore_generation(coordination_dir)
                ):
                    raise BackupConfigurationError(
                        "Restore was queued before another restore"
                    )
                # The destination may have changed while the archive was staged.
                if sorted(manifest.migrations) != current_migrations():
                    raise InvalidBackup("Backup version or migrations do not match")
                _check_media(media_dir)
                recovery = create_backup_locked(backup_dir, media_dir)
                inspect_backup(recovery)
                with transaction.atomic():
                    _load_database(staged)
                    transaction.set_rollback(True)
                _write_journal(
                    journal_path, {"phase": "replacing", "recovery": recovery.name}
                )
                destructive = True
                advance_restore_generation(coordination_dir)
                _replace_data(staged, media_dir)
            except Exception as exc:
                if destructive:
                    raise
                failure = exc
    journal_path.unlink(missing_ok=True)
    _sync_directory(journal_path.parent)
    if failure is not None:
        raise failure
    return recovery


def recover_restore(operation_id):
    """Roll back an interrupted restore using its automatic recovery backup."""
    backup_dir, coordination_dir, media_dir = backup_directories()
    journal_path = _journal_path(coordination_dir, operation_id)
    with resume_interrupted_restore(coordination_dir, operation_id):
        with journal_path.open(encoding="utf-8") as source:
            journal = json.load(source)
        if not isinstance(journal, dict) or set(journal) != {"phase", "recovery"}:
            raise BackupConfigurationError("Invalid restore recovery journal")
        if journal["phase"] == "preparing" and journal["recovery"] is None:
            pass
        elif (
            journal["phase"] == "replacing"
            and isinstance(journal["recovery"], str)
            and RECOVERY_NAME.fullmatch(journal["recovery"])
        ):
            recovery = backup_dir / journal["recovery"]
            with staged_backup(recovery, backup_dir) as (staged, _):
                advance_restore_generation(coordination_dir)
                _replace_data(staged, media_dir)
        else:
            raise BackupConfigurationError("Invalid restore recovery journal")
    journal_path.unlink(missing_ok=True)
    _sync_directory(coordination_dir)
