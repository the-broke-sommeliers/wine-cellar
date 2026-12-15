import threading
import time
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import pytest
from celery.contrib.django.task import DjangoTask
from celery.exceptions import Ignore
from django.core.signals import request_finished
from django.http import HttpResponse, StreamingHttpResponse
from django.test import RequestFactory, override_settings

from wine_cellar import celery_app
from wine_cellar.backup import maintenance
from wine_cellar.backup.maintenance import (
    MaintenanceTimeout,
    get_maintenance_state,
    maintenance_operation,
)
from wine_cellar.backup.middleware import BackupMaintenanceMiddleware
from wine_cellar.backup.tasks import (
    GENERATION_HEADER,
    CoordinatedTask,
    attach_restore_generation,
)


@celery_app.task(name="tests.backup_coordination_task")
def coordination_task():
    return "completed"


def test_middleware_is_disabled_without_configuration():
    request = RequestFactory().get("/")
    response = HttpResponse("normal")
    middleware = BackupMaintenanceMiddleware(lambda request: response)
    with override_settings(BACKUP_COORDINATION_DIR=""):
        assert middleware(request) is response


def test_middleware_blocks_requests_during_maintenance(tmp_path):
    request = RequestFactory().post("/")
    called = []
    middleware = BackupMaintenanceMiddleware(
        lambda request: called.append(True) or HttpResponse("normal")
    )
    with override_settings(BACKUP_COORDINATION_DIR=str(tmp_path)):
        with maintenance_operation(tmp_path, "backup"):
            response = middleware(request)
        assert response.status_code == 503
        assert response["Retry-After"] == "30"
        assert not called
        assert middleware(request).status_code == 200


def test_streaming_response_holds_lock_until_closed(tmp_path):
    middleware = BackupMaintenanceMiddleware(
        lambda request: StreamingHttpResponse(iter([b"content"]))
    )
    with override_settings(BACKUP_COORDINATION_DIR=str(tmp_path)):
        response = middleware(RequestFactory().get("/"))
        with pytest.raises(MaintenanceTimeout):
            with maintenance_operation(tmp_path, "backup", timeout=0):
                pass
        with patch.object(request_finished, "send"):
            response.close()
        with maintenance_operation(tmp_path, "backup", timeout=0):
            pass


def test_view_exception_releases_lock(tmp_path):
    def fail(request):
        raise RuntimeError("view failed")

    with override_settings(BACKUP_COORDINATION_DIR=str(tmp_path)):
        with pytest.raises(RuntimeError, match="view failed"):
            BackupMaintenanceMiddleware(fail)(RequestFactory().get("/"))
        with maintenance_operation(tmp_path, "backup", timeout=0):
            pass


def test_celery_task_waits_for_maintenance(tmp_path, monkeypatch):
    assert isinstance(coordination_task, CoordinatedTask)
    assert isinstance(coordination_task, DjangoTask)
    assert hasattr(coordination_task, "delay_on_commit")

    waiting = threading.Event()
    monkeypatch.setattr(maintenance.logger, "warning", lambda *args: waiting.set())

    def run_task():
        return coordination_task.apply(throw=True).get()

    with override_settings(BACKUP_COORDINATION_DIR=str(tmp_path)):
        with ThreadPoolExecutor(max_workers=1) as executor:
            with maintenance_operation(tmp_path, "backup"):
                future = executor.submit(run_task)
                assert waiting.wait(5)
                assert not future.done()
            assert future.result(timeout=5) == "completed"


def test_eager_task_in_active_request_finishes_while_backup_drains(tmp_path):
    view_started = threading.Event()
    run_task = threading.Event()
    backup_started = threading.Event()

    def view(request):
        view_started.set()
        assert run_task.wait(5)
        assert coordination_task.apply(throw=True).get() == "completed"
        return HttpResponse("done")

    def backup():
        with maintenance_operation(tmp_path, "backup", timeout=5):
            backup_started.set()

    with override_settings(BACKUP_COORDINATION_DIR=str(tmp_path)):
        with ThreadPoolExecutor(max_workers=2) as executor:
            request_future = executor.submit(
                BackupMaintenanceMiddleware(view), RequestFactory().get("/")
            )
            assert view_started.wait(5)
            backup_future = executor.submit(backup)
            deadline = time.monotonic() + 5
            while get_maintenance_state(tmp_path) is None:
                assert time.monotonic() < deadline
                time.sleep(0.01)
            assert not backup_started.is_set()
            run_task.set()
            assert request_future.result(timeout=5).status_code == 200
            backup_future.result(timeout=5)
            assert backup_started.is_set()


def test_tasks_queued_before_restore_are_discarded(tmp_path):
    with override_settings(BACKUP_COORDINATION_DIR=str(tmp_path)):
        headers = {}
        attach_restore_generation(headers=headers)
        assert headers[GENERATION_HEADER] == maintenance.INITIAL_GENERATION
        with maintenance.maintenance_operation(tmp_path, "restore"):
            maintenance.advance_restore_generation(tmp_path)
        coordination_task.push_request(
            headers=headers, is_eager=False, called_directly=False
        )
        try:
            with pytest.raises(Ignore):
                coordination_task()
        finally:
            coordination_task.pop_request()


def test_reserved_task_is_rechecked_after_waiting_for_restore(tmp_path, monkeypatch):
    waiting = threading.Event()
    monkeypatch.setattr(maintenance.logger, "warning", lambda *args: waiting.set())

    def run_task():
        coordination_task.push_request(
            headers={GENERATION_HEADER: maintenance.INITIAL_GENERATION},
            is_eager=False,
            called_directly=False,
        )
        try:
            with pytest.raises(Ignore):
                coordination_task()
        finally:
            coordination_task.pop_request()

    with override_settings(BACKUP_COORDINATION_DIR=str(tmp_path)):
        with ThreadPoolExecutor(max_workers=1) as executor:
            with maintenance_operation(tmp_path, "restore"):
                future = executor.submit(run_task)
                assert waiting.wait(5)
                maintenance.advance_restore_generation(tmp_path)
            future.result(timeout=5)
        new_headers = {}
        attach_restore_generation(headers=new_headers)
        coordination_task.push_request(
            headers=new_headers, is_eager=False, called_directly=False
        )
        try:
            assert coordination_task() == "completed"
        finally:
            coordination_task.pop_request()
