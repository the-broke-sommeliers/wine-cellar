import os
import subprocess
import sys
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings
from django.utils import timezone

from wine_cellar.backup.maintenance import (
    advance_restore_generation,
    get_maintenance_state,
    get_restore_generation,
)
from wine_cellar.backup.restore import recover_restore, restore_backup
from wine_cellar.backup.service import create_backup


@pytest.fixture
def restore_settings(tmp_path):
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
    ):
        yield backups, media


@pytest.mark.django_db(transaction=True)
def test_restore_replaces_data_and_keeps_recovery_backup(restore_settings):
    backups, media = restore_settings
    users = get_user_model().objects
    users.create_user("source-user")
    (media / "source.txt").write_text("source")
    source = create_backup()
    users.create_user("destination-user")
    (media / "source.txt").unlink()
    (media / "destination.txt").write_text("destination")
    Session.objects.create(
        session_key="old-session",
        session_data="not-used",
        expire_date=timezone.now(),
    )
    generation = get_restore_generation(backups)

    recovery = restore_backup(source)

    assert users.filter(username="source-user").exists()
    assert not users.filter(username="destination-user").exists()
    assert not Session.objects.exists()
    assert (media / "source.txt").read_text() == "source"
    assert not (media / "destination.txt").exists()
    assert recovery.is_file() and recovery != source
    assert get_restore_generation(backups) != generation
    assert get_maintenance_state(backups) is None


@pytest.mark.django_db(transaction=True)
def test_failed_restore_stays_in_maintenance_and_recovery_rolls_back(restore_settings):
    backups, media = restore_settings
    users = get_user_model().objects
    users.create_user("source-user")
    (media / "source.txt").write_text("source")
    source = create_backup()
    users.create_user("destination-user")
    (media / "destination.txt").write_text("destination")

    from wine_cellar.backup import restore

    original = restore._replace_data

    def fail_after_replacement(*args):
        original(*args)
        raise OSError("simulated interruption")

    with patch.object(restore, "_replace_data", side_effect=fail_after_replacement):
        with pytest.raises(OSError, match="simulated interruption"):
            restore_backup(source)
    state = get_maintenance_state(backups)
    assert state["operation"] == "restore"
    assert not users.filter(username="destination-user").exists()

    recover_restore(state["id"])
    assert users.filter(username="destination-user").exists()
    assert (media / "destination.txt").read_text() == "destination"
    assert get_maintenance_state(backups) is None


@pytest.mark.django_db(transaction=True)
def test_restore_refuses_stale_operation_and_failed_recovery_backup(restore_settings):
    backups, media = restore_settings
    users = get_user_model().objects
    users.create_user("original")
    (media / "original.txt").write_text("original")
    source = create_backup()
    stale_generation = get_restore_generation(backups)
    advance_restore_generation(backups)
    with pytest.raises(ValueError, match="queued before another restore"):
        restore_backup(source, expected_generation=stale_generation)
    assert get_maintenance_state(backups) is None
    with patch(
        "wine_cellar.backup.restore.create_backup_locked",
        side_effect=OSError("disk full"),
    ):
        with pytest.raises(OSError, match="disk full"):
            restore_backup(source)
    assert users.filter(username="original").exists()
    assert (media / "original.txt").read_text() == "original"
    assert get_maintenance_state(backups) is None


@pytest.mark.django_db(transaction=True)
def test_failed_preflight_preserves_destination_and_database_sequences(
    restore_settings,
):
    backups, _ = restore_settings
    users = get_user_model().objects
    users.create_user("source")
    source = create_backup()
    for number in range(5):
        users.create_user(f"destination-{number}")

    from wine_cellar.backup import restore

    write_journal = restore._write_journal

    def fail_before_replacement(path, journal):
        if journal["phase"] == "replacing":
            raise OSError("journal unavailable")
        write_journal(path, journal)

    with patch.object(restore, "_write_journal", side_effect=fail_before_replacement):
        with pytest.raises(OSError, match="journal unavailable"):
            restore_backup(source)
    assert get_maintenance_state(backups) is None
    assert users.filter(username="destination-4").exists()
    users.create_user("after-failure")


@pytest.mark.django_db(transaction=True)
def test_restore_command_requires_confirmation_and_recovers_failure(restore_settings):
    backups, _ = restore_settings
    users = get_user_model().objects
    users.create_user("source")
    source = create_backup()
    users.create_user("destination")
    with pytest.raises(CommandError, match="requires an archive and --yes"):
        call_command("backup", "restore", str(source))
    assert users.filter(username="destination").exists()

    with patch(
        "wine_cellar.backup.restore._replace_data", side_effect=OSError("failed")
    ):
        with pytest.raises(CommandError, match="failed"):
            call_command("backup", "restore", str(source), yes=True)
    state = get_maintenance_state(backups)
    with pytest.raises(CommandError, match="requires --yes"):
        call_command("backup", "recover", operation_id=state["id"])
    call_command("backup", "recover", operation_id=state["id"], yes=True)
    assert get_maintenance_state(backups) is None
    assert users.filter(username="destination").exists()


@pytest.mark.django_db(transaction=True)
def test_interrupted_recovery_can_be_retried(restore_settings):
    backups, _ = restore_settings
    source = create_backup()
    get_user_model().objects.create_user("destination")
    with patch(
        "wine_cellar.backup.restore._replace_data", side_effect=OSError("failed")
    ):
        with pytest.raises(OSError):
            restore_backup(source)
        operation_id = get_maintenance_state(backups)["id"]
        with pytest.raises(OSError):
            recover_restore(operation_id)
    assert get_maintenance_state(backups)["id"] == operation_id
    recover_restore(operation_id)
    assert get_user_model().objects.filter(username="destination").exists()
    assert get_maintenance_state(backups) is None


@pytest.mark.parametrize("phase", ["preparing", "replacing"])
def test_process_death_is_recoverable(tmp_path, phase):
    backups = tmp_path / "backups"
    media = tmp_path / "media"
    static = tmp_path / "static"
    for path in (backups, media, static):
        path.mkdir()
    env = os.environ.copy()
    env.update(
        DJANGO_SETTINGS_MODULE="wine_cellar.conf.test",
        SQL_ENGINE="django.db.backends.sqlite3",
        SQL_DATABASE=str(tmp_path / "database.sqlite3"),
        BACKUP_DIRECTORY=str(backups),
        BACKUP_COORDINATION_DIR=str(backups),
        TEST_MEDIA=str(media),
        TEST_STATIC=str(static),
    )
    prefix = """
import os
from django.conf import settings
settings.MEDIA_ROOT = os.environ["TEST_MEDIA"]
settings.STATIC_ROOT = os.environ["TEST_STATIC"]
import django
django.setup()
"""
    setup = prefix + """
from pathlib import Path
from django.core.management import call_command
from django.contrib.auth import get_user_model
from wine_cellar.backup.service import create_backup
call_command("migrate", interactive=False, verbosity=0)
get_user_model().objects.create_user("source")
Path(settings.MEDIA_ROOT, "source.txt").write_text("source")
source = create_backup()
get_user_model().objects.create_user("destination")
Path(settings.MEDIA_ROOT, "destination.txt").write_text("destination")
print(source)
"""
    source = subprocess.run(
        [sys.executable, "-c", setup],
        env=env,
        check=True,
        capture_output=True,
        text=True,
        timeout=120,
    ).stdout.strip()
    crash = prefix + """
import sys
from wine_cellar.backup import restore
if sys.argv[2] == "preparing":
    restore.create_backup_locked = lambda *args: os._exit(23)
else:
    original = restore._replace_data
    def replace_and_crash(*args):
        original(*args)
        os._exit(23)
    restore._replace_data = replace_and_crash
restore.restore_backup(sys.argv[1])
"""
    result = subprocess.run(
        [sys.executable, "-c", crash, source, phase],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 23, result.stderr
    recover = prefix + """
from pathlib import Path
from django.contrib.auth import get_user_model
from wine_cellar.backup.maintenance import get_maintenance_state
from wine_cellar.backup.restore import recover_restore
state = get_maintenance_state(settings.BACKUP_COORDINATION_DIR)
assert state["operation"] == "restore"
recover_restore(state["id"])
assert get_maintenance_state(settings.BACKUP_COORDINATION_DIR) is None
assert get_user_model().objects.filter(username="destination").exists()
assert Path(settings.MEDIA_ROOT, "destination.txt").read_text() == "destination"
"""
    subprocess.run(
        [sys.executable, "-c", recover],
        env=env,
        check=True,
        capture_output=True,
        text=True,
        timeout=120,
    )


def _archive_with_fixture(tmp_path, fixture, *, version=None, migrations=None):
    from wine_cellar import __version__
    from wine_cellar.backup.archive import create_archive
    from wine_cellar.backup.service import current_migrations

    database = tmp_path / "fixture.json"
    database.write_text(fixture)
    media = tmp_path / "empty-media"
    media.mkdir(exist_ok=True)
    destination = tmp_path / "backups" / f"{abs(hash(fixture + str(version)))}.zip"
    create_archive(
        destination,
        database,
        media,
        version or __version__,
        current_migrations() if migrations is None else migrations,
    )
    return destination


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    "fixture, kwargs, message",
    [
        ("[]", {"version": "0.0.0"}, "do not match"),
        (
            '[{"model": "sessions.session", "pk": "x", "fields": {}}]',
            {},
            "sessions",
        ),
        ("[]", {}, "system records"),
        ("not json", {}, "Invalid backup database fixture"),
    ],
)
def test_restore_rejects_unusable_backups(restore_settings, fixture, kwargs, message):
    from wine_cellar.backup.archive import InvalidBackup

    backups, _ = restore_settings
    archive = _archive_with_fixture(backups.parent, fixture, **kwargs)
    with pytest.raises(InvalidBackup, match=message):
        restore_backup(archive)
    assert get_maintenance_state(backups) is None


@pytest.mark.django_db(transaction=True)
def test_restore_refuses_media_with_symbolic_links(restore_settings):
    backups, media = restore_settings
    source = create_backup()
    (media / "link").symlink_to(backups)
    with pytest.raises(ValueError, match="symbolic link"):
        restore_backup(source)


@pytest.mark.django_db(transaction=True)
def test_recovery_rejects_invalid_journals(restore_settings):
    import json

    from wine_cellar.backup.maintenance import maintenance_operation

    backups, _ = restore_settings
    with pytest.raises(ValueError, match="operation ID"):
        recover_restore("not-an-id")

    operation_id = "c" * 32
    with pytest.raises(RuntimeError):
        with maintenance_operation(backups, "restore", operation_id=operation_id):
            raise RuntimeError
    journal = backups / f".restore-{operation_id}.json"
    for content in ([], {"phase": "replacing", "recovery": "../../etc/passwd"}):
        journal.write_text(json.dumps(content))
        with pytest.raises(ValueError, match="Invalid restore recovery journal"):
            recover_restore(operation_id)
    assert get_maintenance_state(backups)["id"] == operation_id
