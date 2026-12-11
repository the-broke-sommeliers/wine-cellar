from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.test import override_settings
from django.urls import reverse
from playwright.sync_api import expect

from wine_cellar.apps.wine.tasks import create_backup_task
from wine_cellar.backup import jobs

pytestmark = pytest.mark.e2e


@pytest.mark.django_db(transaction=True)
def test_completed_backup_can_be_downloaded_without_refresh(
    live_server, page, login, tmp_path
):
    backups = tmp_path / "backups"
    backups.mkdir()
    user = get_user_model().objects.create_superuser(
        "backup-admin", "admin@example.invalid", "test"
    )
    with override_settings(
        BACKUP_DIRECTORY=str(backups),
        BACKUP_COORDINATION_DIR=str(backups),
        CELERY_TASK_ALWAYS_EAGER=False,
    ):
        login(user)
        page.goto(f"{live_server.url}{reverse('backup-admin')}")
        with patch.object(create_backup_task, "delay") as delay:
            page.get_by_role("button", name="Create backup").click()
        job_id = delay.call_args.args[0]
        assert page.locator("[data-backup-empty]").is_visible()

        filename = "wine-cellar-20261211T120000Z-012345abcdef.zip"
        archive = backups / filename
        archive.write_bytes(b"backup")
        with patch.object(jobs, "create_backup", return_value=archive):
            create_backup_task.apply(args=[job_id], throw=True)

        link = page.get_by_role("link", name="Download backup", exact=True)
        expect(link).to_be_visible(timeout=10000)
        expect(page.get_by_role("link", name=filename)).to_be_visible()
        expect(page.locator("[data-backup-empty]")).to_be_hidden()
        with page.expect_download() as download:
            link.click()
        assert download.value.suggested_filename == filename
