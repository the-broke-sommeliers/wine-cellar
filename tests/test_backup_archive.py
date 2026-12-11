import json
import stat
from zipfile import ZipFile, ZipInfo

import pytest

from wine_cellar.backup import archive as backup_archive
from wine_cellar.backup.archive import InvalidBackup, create_archive, validate_archive


@pytest.fixture
def backup_files(tmp_path):
    database = tmp_path / "database.json"
    database.write_text('[{"model":"auth.user","pk":1,"fields":{}}]')
    media = tmp_path / "media"
    (media / "users").mkdir(parents=True)
    (media / "users" / "label.jpg").write_bytes(b"image data")
    return database, media


def test_archive_round_trip_and_no_overwrite(tmp_path, backup_files):
    database, media = backup_files
    destination = tmp_path / "backup.zip"
    create_archive(destination, database, media, "1.0", ["auth.0001", "wine.0001"])

    manifest = validate_archive(destination)
    assert manifest.application_version == "1.0"
    assert manifest.migrations == ("auth.0001", "wine.0001")
    with ZipFile(destination) as archive:
        assert archive.read("database.json") == database.read_bytes()
        assert archive.read("media/users/label.jpg") == b"image data"
    assert stat.S_IMODE(destination.stat().st_mode) == 0o600

    original = destination.read_bytes()
    with pytest.raises(FileExistsError):
        create_archive(destination, database, media, "1.0", [])
    assert destination.read_bytes() == original
    assert not list(tmp_path.glob(".backup-*.tmp"))


def test_rejects_modified_file_and_limits(tmp_path, backup_files):
    database, media = backup_files
    original = tmp_path / "original.zip"
    modified = tmp_path / "modified.zip"
    create_archive(original, database, media, "1.0", [])
    with ZipFile(original) as source, ZipFile(modified, "w") as target:
        for name in source.namelist():
            contents = b"modified" if name == "database.json" else source.read(name)
            target.writestr(name, contents)

    with pytest.raises(InvalidBackup, match="Checksum mismatch"):
        validate_archive(modified)
    with pytest.raises(InvalidBackup, match="too many files"):
        validate_archive(original, max_files=2)
    with pytest.raises(InvalidBackup, match="size limit"):
        validate_archive(original, max_uncompressed_size=1)


def test_creation_cleans_up_when_size_limit_is_exceeded(
    tmp_path, backup_files, monkeypatch
):
    database, media = backup_files
    destination = tmp_path / "backup.zip"
    monkeypatch.setattr(backup_archive, "DEFAULT_MAX_UNCOMPRESSED_SIZE", 1)
    with pytest.raises(ValueError, match="size limit"):
        create_archive(destination, database, media, "1.0", [])
    assert not destination.exists()
    assert not list(tmp_path.glob(".backup-*.tmp"))


@pytest.mark.parametrize("name", ["../outside", "media/../outside", "media\\outside"])
def test_rejects_unsafe_paths(tmp_path, name):
    archive_path = tmp_path / "unsafe.zip"
    with ZipFile(archive_path, "w") as archive:
        archive.writestr(name, b"unsafe")
    with pytest.raises(InvalidBackup, match="Unsafe archive path"):
        validate_archive(archive_path)


def test_rejects_symlinks_in_media_and_archives(tmp_path, backup_files):
    database, media = backup_files
    (media / "link").symlink_to(database)
    destination = tmp_path / "backup.zip"
    with pytest.raises(ValueError, match="non-regular file"):
        create_archive(destination, database, media, "1.0", [])
    assert not destination.exists()
    assert not list(tmp_path.glob(".backup-*.tmp"))

    symlink = ZipInfo("media/link")
    symlink.create_system = 3
    symlink.external_attr = (stat.S_IFLNK | 0o777) << 16
    with ZipFile(destination, "w") as archive:
        archive.writestr(symlink, "../database.json")
    with pytest.raises(InvalidBackup, match="not a regular file"):
        validate_archive(destination)


def test_rejects_duplicate_manifest_keys_and_archive_entries(tmp_path, backup_files):
    database, media = backup_files
    original = tmp_path / "original.zip"
    modified = tmp_path / "modified.zip"
    create_archive(original, database, media, "1.0", [])
    with ZipFile(original) as source, ZipFile(modified, "w") as target:
        for name in source.namelist():
            contents = source.read(name)
            if name == "manifest.json":
                manifest = json.loads(contents)
                contents = json.dumps(manifest)[:-1] + ', "format_version": 1}'
            target.writestr(name, contents)
    with pytest.raises(InvalidBackup, match="Duplicate manifest key"):
        validate_archive(modified)

    with ZipFile(modified, "w") as archive:
        archive.writestr("database.json", b"[]")
        with pytest.warns(UserWarning, match="Duplicate name"):
            archive.writestr("database.json", b"[]")
    with pytest.raises(InvalidBackup, match="Duplicate archive entry"):
        validate_archive(modified)


def _write_zip(path, manifest=None, members=None, raw_manifest=None):
    digest = "0" * 64
    base = {
        "format_version": 1,
        "created_at": "2026-01-01T00:00:00+00:00",
        "application_version": "1.0",
        "migrations": [],
        "files": {"database.json": digest},
    }
    base.update(manifest or {})
    with ZipFile(path, "w") as archive:
        archive.writestr(
            "manifest.json",
            raw_manifest if raw_manifest is not None else json.dumps(base),
        )
        for name, data in (members or {"database.json": b""}).items():
            archive.writestr(name, data)
    return path


@pytest.mark.parametrize(
    "manifest, message",
    [
        ({"format_version": 2}, "Unsupported backup format"),
        ({"created_at": ""}, "creation time"),
        ({"application_version": 1}, "application version"),
        ({"migrations": [""]}, "migration list"),
        ({"files": {}}, "database is missing"),
        ({"files": {"database.json": "0" * 64, "other": "0" * 64}}, "Unexpected"),
        ({"files": {"database.json": "xyz"}}, "Invalid checksum"),
    ],
)
def test_rejects_invalid_manifest_fields(tmp_path, manifest, message):
    path = _write_zip(tmp_path / "bad.zip", manifest)
    with pytest.raises(InvalidBackup, match=message):
        validate_archive(path)


def test_rejects_malformed_manifest_documents(tmp_path):
    with pytest.raises(InvalidBackup, match="Invalid backup manifest"):
        validate_archive(_write_zip(tmp_path / "a.zip", raw_manifest="{not json"))
    with pytest.raises(InvalidBackup, match="manifest fields"):
        validate_archive(_write_zip(tmp_path / "b.zip", raw_manifest="[]"))


def test_rejects_missing_manifest_and_mismatched_entries(tmp_path):
    missing = tmp_path / "missing.zip"
    with ZipFile(missing, "w") as archive:
        archive.writestr("database.json", b"")
    with pytest.raises(InvalidBackup, match="manifest is missing"):
        validate_archive(missing)

    extra = _write_zip(
        tmp_path / "extra.zip", members={"database.json": b"", "media/x": b""}
    )
    with pytest.raises(InvalidBackup, match="do not match"):
        validate_archive(extra)


def test_rejects_unsupported_entries():
    encrypted = ZipInfo("database.json")
    encrypted.flag_bits = 1
    with pytest.raises(InvalidBackup, match="Encrypted"):
        backup_archive._validate_member(encrypted)

    unsupported = ZipInfo("database.json")
    unsupported.compress_type = 12
    with pytest.raises(InvalidBackup, match="compression"):
        backup_archive._validate_member(unsupported)


def test_creation_validates_inputs(tmp_path, backup_files):
    database, media = backup_files
    destination = tmp_path / "backup.zip"
    with pytest.raises(ValueError, match="version is required"):
        create_archive(destination, database, media, "", [])
    with pytest.raises(ValueError, match="nonempty strings"):
        create_archive(destination, database, media, "1.0", [""])
    with pytest.raises(ValueError, match="not a regular file"):
        create_archive(destination, tmp_path, media, "1.0", [])
    with pytest.raises(ValueError, match="not a directory"):
        create_archive(destination, database, tmp_path / "missing", "1.0", [])

    (media / "link").symlink_to(media / "users")
    with pytest.raises(ValueError, match="symbolic link"):
        create_archive(destination, database, media, "1.0", [])
    assert not list(tmp_path.glob(".backup-*.tmp"))


def test_creation_rejects_too_many_files(tmp_path, backup_files, monkeypatch):
    database, media = backup_files
    monkeypatch.setattr(backup_archive, "DEFAULT_MAX_FILES", 2)
    with pytest.raises(ValueError, match="too many files"):
        create_archive(tmp_path / "backup.zip", database, media, "1.0", [])
