from django.apps import AppConfig


class CellarConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "wine_cellar.apps.cellar"

    def ready(self):
        import wine_cellar.apps.cellar.signals  # noqa: F401
