from django.apps import AppConfig


class OversellConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "oversell_app"
    verbose_name = "防超卖"
