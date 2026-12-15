import hashlib
import hmac
import json
import os
import stat
import tempfile
import zlib
from dataclasses import dataclass
from datetime import datetime, timezone
from itertools import chain
from pathlib import Path, PurePosixPath
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile, ZipInfo

from wine_cellar.backup.maintenance import _sync_directory

FORMAT_VERSION = 1
MANIFEST_NAME = "manifest.json"
DATABASE_NAME = "database.json"
MAX_MANIFEST_SIZE = 4 * 1024 * 1024
DEFAULT_MAX_FILES = 100_000
DEFAULT_MAX_UNCOMPRESSED_SIZE = 10 * 1024**3
CHUNK_SIZE = 1024 * 1024


class InvalidBackup(ValueError):
    pass


@dataclass(frozen=True)
class BackupManifest:
    created_at: str
    application_version: str
    migrations: tuple[str, ...]
    files: dict[str, str]


def _copy_and_hash(source, destination):
    digest = hashlib.sha256()
    while chunk := source.read(CHUNK_SIZE):
        digest.update(chunk)
        if destination is not None:
            destination.write(chunk)
    return digest.hexdigest()


def _media_files(media_root):
    media_root = Path(media_root)
    if media_root.is_symlink() or not media_root.is_dir():
        raise ValueError(f"Media root is not a directory: {media_root}")

    def raise_walk_error(error):
        raise error

    for root, dirs, files in os.walk(
        media_root, followlinks=False, onerror=raise_walk_error
    ):
        root = Path(root)
        dirs.sort()
        files.sort()
        for name in dirs:
            path = root / name
            if path.is_symlink():
                raise ValueError(f"Media contains a symbolic link: {path}")
        for name in files:
            path = root / name
            if not stat.S_ISREG(path.lstat().st_mode):
                raise ValueError(f"Media contains a non-regular file: {path}")
            yield path, f"media/{path.relative_to(media_root).as_posix()}"


def create_archive(
    destination, database_file, media_root, application_version, migrations
):
    """Package a database fixture and media captured while writes are stopped."""
    destination = Path(destination)
    if not application_version or not isinstance(application_version, str):
        raise ValueError("An application version is required")
    migrations = tuple(migrations)
    if any(not isinstance(item, str) or not item for item in migrations):
        raise ValueError("Migrations must be nonempty strings")
    database_file = Path(database_file)
    if not stat.S_ISREG(database_file.lstat().st_mode):
        raise ValueError(f"Database fixture is not a regular file: {database_file}")

    file_descriptor, temporary_name = tempfile.mkstemp(
        prefix=".backup-", suffix=".tmp", dir=destination.parent
    )
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(file_descriptor, "w+b") as output:
            with ZipFile(
                output, "w", compression=ZIP_DEFLATED, allowZip64=True
            ) as archive:
                checksums = {}
                sources = chain(
                    [(database_file, DATABASE_NAME)], _media_files(media_root)
                )
                total_size = 0
                for source_path, archive_name in sources:
                    if len(checksums) + 2 > DEFAULT_MAX_FILES:
                        raise ValueError("Backup contains too many files")
                    total_size += source_path.stat().st_size
                    if total_size > DEFAULT_MAX_UNCOMPRESSED_SIZE:
                        raise ValueError("Backup exceeds the uncompressed size limit")
                    _validate_member_name(archive_name)
                    with (
                        source_path.open("rb") as source,
                        archive.open(archive_name, "w", force_zip64=True) as target,
                    ):
                        checksums[archive_name] = _copy_and_hash(source, target)
                manifest = {
                    "format_version": FORMAT_VERSION,
                    "created_at": datetime.now(timezone.utc).isoformat(),
                    "application_version": application_version,
                    "migrations": list(migrations),
                    "files": checksums,
                }
                encoded = json.dumps(manifest, separators=(",", ":")).encode("utf-8")
                if len(encoded) > MAX_MANIFEST_SIZE:
                    raise ValueError("Backup manifest is too large")
                if total_size + len(encoded) > DEFAULT_MAX_UNCOMPRESSED_SIZE:
                    raise ValueError("Backup exceeds the uncompressed size limit")
                archive.writestr(MANIFEST_NAME, encoded)
            output.flush()
            os.fsync(output.fileno())
        os.link(temporary_path, destination)
        _sync_directory(destination.parent)
    finally:
        temporary_path.unlink(missing_ok=True)


def _validate_member_name(name):
    path = PurePosixPath(name)
    if (
        not name
        or "\\" in name
        or "\x00" in name
        or path.is_absolute()
        or any(part in ("", ".", "..") for part in name.split("/"))
        or str(path) != name
    ):
        raise InvalidBackup(f"Unsafe archive path: {name!r}")


def _validate_member(info):
    _validate_member_name(info.filename)
    mode = info.external_attr >> 16
    if info.is_dir() or stat.S_IFMT(mode) not in (0, stat.S_IFREG):
        raise InvalidBackup(f"Archive entry is not a regular file: {info.filename}")
    if info.flag_bits & 1:
        raise InvalidBackup("Encrypted archive entries are not supported")
    if info.compress_type not in (ZIP_DEFLATED, ZIP_STORED):
        raise InvalidBackup("Unsupported archive compression")


def _parse_manifest(data):
    def unique_keys(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise InvalidBackup(f"Duplicate manifest key: {key}")
            result[key] = value
        return result

    try:
        manifest = json.loads(data, object_pairs_hook=unique_keys)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InvalidBackup("Invalid backup manifest") from exc

    if not isinstance(manifest, dict) or set(manifest) != {
        "format_version",
        "created_at",
        "application_version",
        "migrations",
        "files",
    }:
        raise InvalidBackup("Invalid backup manifest fields")
    if (
        type(manifest["format_version"]) is not int
        or manifest["format_version"] != FORMAT_VERSION
    ):
        raise InvalidBackup("Unsupported backup format")
    if not isinstance(manifest["created_at"], str) or not manifest["created_at"]:
        raise InvalidBackup("Invalid backup creation time")
    if (
        not isinstance(manifest["application_version"], str)
        or not manifest["application_version"]
    ):
        raise InvalidBackup("Invalid application version")
    migrations = manifest["migrations"]
    if not isinstance(migrations, list) or any(
        not isinstance(item, str) or not item for item in migrations
    ):
        raise InvalidBackup("Invalid migration list")
    files = manifest["files"]
    if not isinstance(files, dict) or DATABASE_NAME not in files:
        raise InvalidBackup("Backup database is missing")
    for name, digest in files.items():
        _validate_member_name(name)
        if name != DATABASE_NAME and not name.startswith("media/"):
            raise InvalidBackup(f"Unexpected backup file: {name}")
        if (
            not isinstance(digest, str)
            or len(digest) != 64
            or any(character not in "0123456789abcdef" for character in digest)
        ):
            raise InvalidBackup(f"Invalid checksum for {name}")
    return BackupManifest(
        created_at=manifest["created_at"],
        application_version=manifest["application_version"],
        migrations=tuple(migrations),
        files=files,
    )


def validate_archive(
    source,
    *,
    max_files=DEFAULT_MAX_FILES,
    max_uncompressed_size=DEFAULT_MAX_UNCOMPRESSED_SIZE,
):
    """Validate archive structure and checksums without extracting its contents."""
    try:
        with ZipFile(source) as archive:
            entries = archive.infolist()
            if len(entries) > max_files:
                raise InvalidBackup("Backup contains too many files")
            if sum(entry.file_size for entry in entries) > max_uncompressed_size:
                raise InvalidBackup("Backup exceeds the uncompressed size limit")
            entries_by_name: dict[str, ZipInfo] = {}
            for entry in entries:
                _validate_member(entry)
                if entry.filename in entries_by_name:
                    raise InvalidBackup(f"Duplicate archive entry: {entry.filename}")
                entries_by_name[entry.filename] = entry
            manifest_entry = entries_by_name.get(MANIFEST_NAME)
            if manifest_entry is None or manifest_entry.file_size > MAX_MANIFEST_SIZE:
                raise InvalidBackup("Backup manifest is missing or too large")
            manifest = _parse_manifest(archive.read(manifest_entry))
            if set(entries_by_name) != set(manifest.files) | {MANIFEST_NAME}:
                raise InvalidBackup("Archive entries do not match the manifest")
            for name, expected_digest in manifest.files.items():
                with archive.open(entries_by_name[name]) as member:
                    actual_digest = _copy_and_hash(member, None)
                if not hmac.compare_digest(actual_digest, expected_digest):
                    raise InvalidBackup(f"Checksum mismatch: {name}")
            return manifest
    except (BadZipFile, EOFError, zlib.error) as exc:
        raise InvalidBackup("Invalid or corrupt ZIP archive") from exc
