import fcntl
import json
import logging
import math
import os
import tempfile
import threading
import time
import uuid
from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
from pathlib import Path

STATE_NAME = "maintenance.json"
GATE_NAME = ".maintenance-gate.lock"
OPERATION_NAME = ".maintenance-operation.lock"
WRITERS_NAME = ".maintenance-writers.lock"
GENERATION_NAME = ".restore-generation"
INITIAL_GENERATION = "initial"

logger = logging.getLogger(__name__)
_thread_state = threading.local()


class MaintenanceError(RuntimeError):
    pass


class MaintenanceActive(MaintenanceError):
    pass


class MaintenanceTimeout(MaintenanceError):
    pass


class MaintenanceStateError(MaintenanceError):
    pass


@contextmanager
def _lock(path, mode, *, blocking=True):
    flags = os.O_CREAT | os.O_RDWR
    flags |= getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags, 0o600)
    locked = False
    try:
        fcntl.flock(fd, mode | (0 if blocking else fcntl.LOCK_NB))
        locked = True
        yield fd
    finally:
        if locked:
            fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def _sync_directory(directory):
    fd = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def get_restore_generation(directory):
    path = Path(directory) / GENERATION_NAME
    try:
        value = path.read_text(encoding="ascii")
    except FileNotFoundError:
        return INITIAL_GENERATION
    if len(value) != 32 or any(char not in "0123456789abcdef" for char in value):
        raise MaintenanceStateError("Invalid restore generation")
    return value


def advance_restore_generation(directory):
    directory = Path(directory)
    fd, name = tempfile.mkstemp(prefix=".generation-", dir=directory)
    temporary_path = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="ascii") as output:
            output.write(uuid.uuid4().hex)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary_path, directory / GENERATION_NAME)
        _sync_directory(directory)
    finally:
        temporary_path.unlink(missing_ok=True)


def _write_state(directory, state):
    fd, name = tempfile.mkstemp(prefix=".maintenance-", suffix=".tmp", dir=directory)
    temporary_path = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(state, file, separators=(",", ":"))
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary_path, directory / STATE_NAME)
        _sync_directory(directory)
    finally:
        temporary_path.unlink(missing_ok=True)


def _read_state(directory):
    path = directory / STATE_NAME
    try:
        with path.open("rb") as file:
            raw = file.read(4097)
    except FileNotFoundError:
        return None
    if len(raw) > 4096:
        raise MaintenanceStateError("Maintenance state is too large")
    try:
        state = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise MaintenanceStateError("Invalid maintenance state") from exc
    if (
        not isinstance(state, dict)
        or set(state) != {"id", "operation", "started_at"}
        or not isinstance(state["id"], str)
        or not state["id"]
        or state["operation"] not in ("backup", "restore")
        or not isinstance(state["started_at"], str)
        or not state["started_at"]
    ):
        raise MaintenanceStateError("Invalid maintenance state")
    return state


def get_maintenance_state(directory):
    """Return durable maintenance state, including after an interrupted process."""
    directory = Path(directory)
    with _lock(directory / GATE_NAME, fcntl.LOCK_SH):
        return _read_state(directory)


def _clear_state(directory, expected_id):
    state = _read_state(directory)
    if state is None or state["id"] != expected_id:
        raise MaintenanceStateError("Maintenance state does not match the operation")
    (directory / STATE_NAME).unlink()
    _sync_directory(directory)


@contextmanager
def application_write(directory):
    """Guard a write; all processes must use the same lock-capable directory."""
    directory = Path(directory)
    with ExitStack() as locks:
        with _lock(directory / GATE_NAME, fcntl.LOCK_SH):
            if _read_state(directory) is not None:
                raise MaintenanceActive("Backup or restore is in progress")
            writer_fd = locks.enter_context(
                _lock(directory / WRITERS_NAME, fcntl.LOCK_SH)
            )
        yield writer_fd


def _active_write_scopes():
    if getattr(_thread_state, "pid", None) != os.getpid():
        _thread_state.pid = os.getpid()
        _thread_state.writes = {}
    return _thread_state.writes


def in_application_write_scope(directory):
    return Path(directory).resolve() in _active_write_scopes()


@contextmanager
def application_write_scope(directory):
    """Track nested synchronous work while an application write lock is held."""
    directory = Path(directory).resolve()
    writes = _active_write_scopes()
    writes[directory] = writes.get(directory, 0) + 1
    try:
        yield
    finally:
        writes[directory] -= 1
        if not writes[directory]:
            del writes[directory]


@contextmanager
def wait_for_application_write(directory, *, poll_interval=1):
    """Wait for maintenance to finish before executing a background task."""
    if poll_interval <= 0:
        raise ValueError("Poll interval must be positive")
    waiting = False
    with ExitStack() as locks:
        while True:
            try:
                writer_fd = locks.enter_context(application_write(directory))
            except MaintenanceActive:
                if not waiting:
                    logger.warning("Application work is waiting for maintenance")
                    waiting = True
                time.sleep(poll_interval)
            else:
                break
        if waiting:
            logger.info("Application work resumed after maintenance")
        yield writer_fd


@contextmanager
def maintenance_operation(directory, operation, *, timeout=30, operation_id=None):
    """Block new writes, drain active writes and hold an exclusive operation lock."""
    if operation not in ("backup", "restore"):
        raise ValueError("Operation must be 'backup' or 'restore'")
    if not math.isfinite(timeout) or timeout < 0:
        raise ValueError("Timeout must be finite and nonnegative")
    if operation_id is not None and (
        len(operation_id) != 32
        or any(char not in "0123456789abcdef" for char in operation_id)
    ):
        raise ValueError("Invalid maintenance operation ID")
    directory = Path(directory)
    with ExitStack() as operation_locks:
        try:
            operation_locks.enter_context(
                _lock(directory / OPERATION_NAME, fcntl.LOCK_EX, blocking=False)
            )
        except BlockingIOError as exc:
            raise MaintenanceActive("Another maintenance operation is active") from exc
        state = {
            "id": operation_id or uuid.uuid4().hex,
            "operation": operation,
            "started_at": datetime.now(timezone.utc).isoformat(),
        }
        with _lock(directory / GATE_NAME, fcntl.LOCK_EX):
            if _read_state(directory) is not None:
                raise MaintenanceActive("Maintenance state requires recovery")
            _write_state(directory, state)

        entered = False
        try:
            with ExitStack() as writer_locks:
                deadline = time.monotonic() + timeout
                while True:
                    try:
                        writer_locks.enter_context(
                            _lock(
                                directory / WRITERS_NAME, fcntl.LOCK_EX, blocking=False
                            )
                        )
                    except BlockingIOError:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            raise MaintenanceTimeout(
                                "Timed out waiting for active writes"
                            )
                        time.sleep(min(0.05, remaining))
                    else:
                        break
                entered = True
                completed = False
                try:
                    yield state
                    completed = True
                finally:
                    if completed or operation == "backup":
                        with _lock(directory / GATE_NAME, fcntl.LOCK_EX):
                            _clear_state(directory, state["id"])
        finally:
            if not entered:
                with _lock(directory / GATE_NAME, fcntl.LOCK_EX):
                    _clear_state(directory, state["id"])


def recover_interrupted_operation(directory, expected_id):
    """Clear an interrupted state after an operator verifies data is safe."""
    directory = Path(directory)
    with ExitStack() as locks:
        try:
            locks.enter_context(
                _lock(directory / OPERATION_NAME, fcntl.LOCK_EX, blocking=False)
            )
        except BlockingIOError as exc:
            raise MaintenanceActive("A maintenance operation is active") from exc
        with _lock(directory / GATE_NAME, fcntl.LOCK_EX):
            state = _read_state(directory)
            if state is not None and state["operation"] != "backup":
                raise MaintenanceStateError("Restore requires recovery, not clearing")
            try:
                locks.enter_context(
                    _lock(directory / WRITERS_NAME, fcntl.LOCK_EX, blocking=False)
                )
            except BlockingIOError as exc:
                raise MaintenanceActive("An application write is active") from exc
            _clear_state(directory, expected_id)


@contextmanager
def resume_interrupted_restore(directory, expected_id):
    """Keep maintenance active while an interrupted restore is rolled back."""
    directory = Path(directory)
    with ExitStack() as locks:
        try:
            locks.enter_context(
                _lock(directory / OPERATION_NAME, fcntl.LOCK_EX, blocking=False)
            )
        except BlockingIOError as exc:
            raise MaintenanceActive("A maintenance operation is active") from exc
        with _lock(directory / GATE_NAME, fcntl.LOCK_EX):
            state = _read_state(directory)
            if (
                state is None
                or state["id"] != expected_id
                or state["operation"] != "restore"
            ):
                raise MaintenanceStateError("Interrupted restore does not match")
            try:
                locks.enter_context(
                    _lock(directory / WRITERS_NAME, fcntl.LOCK_EX, blocking=False)
                )
            except BlockingIOError as exc:
                raise MaintenanceActive("An application write is active") from exc
        yield state
        with _lock(directory / GATE_NAME, fcntl.LOCK_EX):
            _clear_state(directory, expected_id)
