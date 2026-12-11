"""
Django system checks for UPR (run by `manage.py check`, runserver and migrate).
"""
from django.conf import settings
from django.core.checks import Tags, Warning, Error, register

KNOWN_CONFIG_KEYS = {
    # registry
    "validate_on_startup",
    "strict_mode",
    "auto_sync",
    "orphan_action",
    # app
    "autodiscover",
    "config_module",
    "cache_timeout",
    "report_unregistered_actions",
    # management API
    "can_manage_permissions",
    "grantable_permissions",
}


def _config():
    return getattr(settings, "UPR_CONFIG", {}) or {}


@register("upr")
def check_config_keys(app_configs, **kwargs):
    unknown = sorted(set(_config()) - KNOWN_CONFIG_KEYS)
    return [
        Warning(
            f"Unknown UPR_CONFIG key {key!r}; it is ignored.",
            hint=f"Known keys: {', '.join(sorted(KNOWN_CONFIG_KEYS))}",
            id="upr.W001",
        )
        for key in unknown
    ]


@register("upr")
def check_registry(app_configs, **kwargs):
    from .registry import get_registry

    errors = []
    registry = get_registry()
    for message in registry.validate():
        errors.append(Error(message, id="upr.E001"))
    if not registry.get_all_permission_keys():
        errors.append(
            Warning(
                "No UPR permissions are registered.",
                hint="Define modules in <app>/upr_config.py (autodiscovered), "
                "or import your config module in an AppConfig.ready().",
                id="upr.W002",
            )
        )
    return errors


@register("upr", Tags.caches)
def check_cache_backend(app_configs, **kwargs):
    if settings.DEBUG:
        return []
    backend = settings.CACHES.get("default", {}).get("BACKEND", "")
    if backend.endswith(("LocMemCache", "DummyCache")):
        return [
            Warning(
                f"UPR caches user permissions in the default cache ({backend}).",
                hint="Each worker process keeps its own LocMemCache, so a revoked "
                "permission can keep working in other workers until the cache "
                "timeout. Use a shared cache such as Redis in production.",
                id="upr.W003",
            )
        ]
    return []


@register("upr")
def check_migrations_location(app_configs, **kwargs):
    """
    The library ships no migrations; the project generates them. Without
    MIGRATION_MODULES they are written into site-packages and lost on reinstall.
    """
    modules = getattr(settings, "MIGRATION_MODULES", {}) or {}
    if "django_permission_engine" in modules:
        return []
    import os
    import django_permission_engine

    package_dir = os.path.dirname(django_permission_engine.__file__)
    if "site-packages" in package_dir or "dist-packages" in package_dir:
        return [
            Warning(
                "django_permission_engine migrations would be stored inside the "
                "installed package and lost on reinstall or upgrade.",
                hint="Set MIGRATION_MODULES = {'django_permission_engine': "
                "'<your_app>.upr_migrations'} and commit that folder.",
                id="upr.W004",
            )
        ]
    return []


@register("upr", Tags.urls)
def check_unregistered_actions(app_configs, **kwargs):
    if not _config().get("report_unregistered_actions", False):
        return []
    from .introspection import find_unregistered_actions

    warnings = []
    for item in find_unregistered_actions():
        if item.module_registered:
            msg = (
                f"{item.view}: action {item.action!r} has no registered permission "
                f"{item.permission_key!r}; any authenticated user can call it."
            )
            hint = "Add it to the module's actions/crud if it should be protected."
        else:
            msg = (
                f"{item.view}: module {item.module!r} is not registered, so action "
                f"{item.action!r} is not permission-checked."
            )
            hint = "Check the module name for typos."
        warnings.append(Warning(msg, hint=hint, obj=item.route, id="upr.W005"))
    return warnings
