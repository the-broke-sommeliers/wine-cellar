from django.conf import settings
from django.db.models.signals import post_save, pre_delete
from django.dispatch import receiver

from wine_cellar.apps.cellar.services import (
    create_cellar,
    personal_cellar_name,
    release_user_cellars,
)


@receiver(post_save, sender=settings.AUTH_USER_MODEL)
def create_personal_cellar(sender, instance, created, **kwargs):
    if created:
        create_cellar(instance, personal_cellar_name(instance))


@receiver(pre_delete, sender=settings.AUTH_USER_MODEL)
def release_cellars(sender, instance, **kwargs):
    release_user_cellars(instance)
