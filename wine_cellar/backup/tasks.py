import logging

from celery.contrib.django.task import DjangoTask
from celery.exceptions import Ignore
from celery.signals import before_task_publish
from django.conf import settings

from wine_cellar.backup.maintenance import (
    INITIAL_GENERATION,
    application_write_scope,
    get_restore_generation,
    in_application_write_scope,
    wait_for_application_write,
)

GENERATION_HEADER = "wine_cellar_restore_generation"
logger = logging.getLogger(__name__)


@before_task_publish.connect
def attach_restore_generation(headers=None, **kwargs):
    directory = settings.BACKUP_COORDINATION_DIR
    if not directory or headers is None:
        return
    if in_application_write_scope(directory):
        headers[GENERATION_HEADER] = get_restore_generation(directory)
    else:
        with wait_for_application_write(directory):
            headers[GENERATION_HEADER] = get_restore_generation(directory)


class CoordinatedTask(DjangoTask):
    abstract = True

    def __call__(self, *args, **kwargs):
        directory = settings.BACKUP_COORDINATION_DIR
        if not directory or in_application_write_scope(directory):
            return super().__call__(*args, **kwargs)
        with wait_for_application_write(directory), application_write_scope(directory):
            if not self.request.is_eager and not self.request.called_directly:
                headers = self.request.headers or {}
                generation = headers.get(GENERATION_HEADER, INITIAL_GENERATION)
                if generation != get_restore_generation(directory):
                    logger.warning(
                        "Discarding task queued before a restore: %s", self.name
                    )
                    raise Ignore()
            return super().__call__(*args, **kwargs)
