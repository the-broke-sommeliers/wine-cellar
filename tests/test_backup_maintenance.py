import os
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from wine_cellar.backup.maintenance import (
    MaintenanceActive,
    MaintenanceStateError,
    MaintenanceTimeout,
    application_write,
    get_maintenance_state,
    maintenance_operation,
    recover_interrupted_operation,
    resume_interrupted_restore,
)


def test_maintenance_drains_existing_process_and_blocks_new_writes(tmp_path):
    script = """
import sys
from wine_cellar.backup.maintenance import application_write
with application_write(sys.argv[1]):
    print("ready", flush=True)
    sys.stdin.readline()
"""
    process = subprocess.Popen(
        [sys.executable, "-c", script, str(tmp_path)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    entered = threading.Event()
    release = threading.Event()

    def run_backup():
        with maintenance_operation(tmp_path, "backup", timeout=5):
            entered.set()
            assert release.wait(5)

    try:
        assert process.stdout.readline().strip() == "ready"
        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(run_backup)
            deadline = time.monotonic() + 5
            while get_maintenance_state(tmp_path) is None:
                assert time.monotonic() < deadline
                time.sleep(0.01)

            assert not entered.is_set()
            with pytest.raises(MaintenanceActive):
                with application_write(tmp_path):
                    pytest.fail("A new write started during maintenance")
            with pytest.raises(MaintenanceActive):
                recover_interrupted_operation(
                    tmp_path, get_maintenance_state(tmp_path)["id"]
                )

            process.communicate(input="\n", timeout=5)
            assert process.returncode == 0
            assert entered.wait(5)
            with pytest.raises(MaintenanceActive):
                with application_write(tmp_path):
                    pytest.fail("A new write started during backup")
            release.set()
            future.result(timeout=5)
    finally:
        release.set()
        if process.poll() is None:
            process.communicate(input="\n", timeout=5)

    assert get_maintenance_state(tmp_path) is None
    with application_write(tmp_path):
        pass


def test_operation_timeout_leaves_existing_writes_usable(tmp_path):
    with application_write(tmp_path):
        with pytest.raises(MaintenanceTimeout):
            with maintenance_operation(tmp_path, "backup", timeout=0):
                pytest.fail("Maintenance started while a write was active")
        assert get_maintenance_state(tmp_path) is None
        with application_write(tmp_path):
            pass


def test_failed_restore_requires_explicit_recovery(tmp_path):
    with pytest.raises(RuntimeError, match="restore failed"):
        with maintenance_operation(tmp_path, "restore") as state:
            operation_id = state["id"]
            raise RuntimeError("restore failed")

    assert get_maintenance_state(tmp_path)["id"] == operation_id
    with pytest.raises(MaintenanceActive):
        with application_write(tmp_path):
            pass
    with pytest.raises(MaintenanceStateError):
        recover_interrupted_operation(tmp_path, "wrong-id")
    with resume_interrupted_restore(tmp_path, operation_id):
        pass
    assert get_maintenance_state(tmp_path) is None


def test_failed_backup_clears_maintenance_state(tmp_path):
    with pytest.raises(RuntimeError, match="backup failed"):
        with maintenance_operation(tmp_path, "backup"):
            raise RuntimeError("backup failed")
    assert get_maintenance_state(tmp_path) is None


def test_operation_surfaces_blocking_io_errors(tmp_path):
    with pytest.raises(BlockingIOError, match="storage error"):
        with maintenance_operation(tmp_path, "backup"):
            raise BlockingIOError("storage error")
    assert get_maintenance_state(tmp_path) is None


def test_live_operation_cannot_be_recovered_or_overlapped(tmp_path):
    with maintenance_operation(tmp_path, "restore") as state:
        with pytest.raises(MaintenanceActive):
            with maintenance_operation(tmp_path, "backup"):
                pass
        with pytest.raises(MaintenanceActive):
            with resume_interrupted_restore(tmp_path, state["id"]):
                pass
        assert get_maintenance_state(tmp_path) == state
    assert get_maintenance_state(tmp_path) is None


def test_process_crash_leaves_state_blocking_writes(tmp_path):
    script = """
import os
import sys
from wine_cellar.backup.maintenance import maintenance_operation
with maintenance_operation(sys.argv[1], "restore"):
    os._exit(0)
"""
    subprocess.run([sys.executable, "-c", script, str(tmp_path)], check=True, timeout=5)
    state = get_maintenance_state(tmp_path)
    assert state["operation"] == "restore"
    with pytest.raises(MaintenanceActive):
        with application_write(tmp_path):
            pass
    with pytest.raises(MaintenanceStateError, match="requires recovery"):
        recover_interrupted_operation(tmp_path, state["id"])
    with resume_interrupted_restore(tmp_path, state["id"]):
        pass
    assert get_maintenance_state(tmp_path) is None


def test_invalid_maintenance_state_fails_closed(tmp_path):
    (tmp_path / "maintenance.json").write_bytes(b"\xff")
    with pytest.raises(MaintenanceStateError):
        get_maintenance_state(tmp_path)
    with pytest.raises(MaintenanceStateError):
        with application_write(tmp_path):
            pass


def test_guarded_startup_holds_lock_until_command_exits(tmp_path):
    env = os.environ.copy()
    env["DJANGO_SETTINGS_MODULE"] = "wine_cellar.conf.test"
    env["BACKUP_COORDINATION_DIR"] = str(tmp_path)
    script = 'import sys; print("ready", flush=True); sys.stdin.readline()'
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "wine_cellar.backup.guarded",
            sys.executable,
            "-c",
            script,
        ],
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert process.stdout.readline().strip() == "ready"
        with pytest.raises(MaintenanceTimeout):
            with maintenance_operation(tmp_path, "backup", timeout=0):
                pytest.fail("Backup started during application startup")
    finally:
        stdout, stderr = process.communicate(input="\n", timeout=5)
    assert process.returncode == 0, (stdout, stderr)
    with maintenance_operation(tmp_path, "backup", timeout=0):
        pass


def test_guarded_startup_waits_until_maintenance_finishes(tmp_path):
    env = os.environ.copy()
    env["DJANGO_SETTINGS_MODULE"] = "wine_cellar.conf.test"
    env["BACKUP_COORDINATION_DIR"] = str(tmp_path)
    marker = tmp_path / "started"
    script = "from pathlib import Path; import sys; Path(sys.argv[1]).touch()"
    process = None
    try:
        with maintenance_operation(tmp_path, "backup"):
            process = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "wine_cellar.backup.guarded",
                    sys.executable,
                    "-c",
                    script,
                    str(marker),
                ],
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            assert "waiting for maintenance" in process.stderr.readline()
            assert not marker.exists()
    finally:
        if process is not None:
            stdout, stderr = process.communicate(timeout=5)
    assert process.returncode == 0, (stdout, stderr)
    assert marker.exists()
