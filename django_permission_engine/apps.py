"""
Django app configuration for Permission Engine
"""
from django.apps import AppConfig


class PermissionEngineConfig(AppConfig):
    """Django app configuration for Permission Engine"""

    default_auto_field = "django.db.models.BigAutoField"
    name = "django_permission_engine"
    verbose_name = "Permission Engine"

    def ready(self):
        """Called when Django starts"""
        from django.conf import settings
        from django.db.models.signals import post_delete, post_migrate, post_save

        from . import checks  # noqa: F401  (registers system checks)
        from .models import get_group_model, invalidate_cache_on_group_change

        # Cache invalidation for the (swappable) group model. A module-level
        # function is used so the signal's weak reference stays alive.
        group_model = get_group_model()
        post_save.connect(
            invalidate_cache_on_group_change,
            sender=group_model,
            dispatch_uid="upr_group_model_saved",
        )
        post_delete.connect(
            invalidate_cache_on_group_change,
            sender=group_model,
            dispatch_uid="upr_group_model_deleted",
        )

        upr_config = getattr(settings, "UPR_CONFIG", {}) or {}

        # Import <app>.upr_config for every installed app, so the registry is
        # complete before validation runs (like admin.autodiscover()).
        if upr_config.get("autodiscover", True):
            from django.utils.module_loading import autodiscover_modules
            autodiscover_modules(upr_config.get("config_module", "upr_config"))

        if upr_config.get("validate_on_startup", False):
            from .registry import get_registry
            registry = get_registry()
            errors = registry.validate()
            if errors and registry.strict_mode:
                from django.core.exceptions import ImproperlyConfigured
                raise ImproperlyConfigured(f"Registry validation failed: {errors}")

        # Database work does not belong in ready(); auto_sync runs after migrate.
        if upr_config.get("auto_sync", False):
            post_migrate.connect(_auto_sync, sender=self, dispatch_uid="upr_auto_sync")


def _auto_sync(sender, **kwargs):
    from .registry import get_registry
    get_registry().sync()
