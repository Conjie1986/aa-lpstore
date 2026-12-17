from django.apps import AppConfig

from . import __version__


class LpStoreConfig(AppConfig):
    name = "lpstore"
    label = "lpstore"
    verbose_name = f"LP Store Analyzer v{__version__}"
    default_auto_field = "django.db.models.BigAutoField"
